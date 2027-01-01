"""Run a bounded list of queries against one open project."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json

from smc2_index import Project


MAX_INPUT_BYTES = 1024**2
# Batch receipts also enter an agent context: same 500 KB stdout red line.
MAX_OUTPUT_BYTES = 500_000
MAX_REQUESTS = 32
# One subquery is a command line, not a document: cap each argument and the
# whole job so a weak agent pasting a large text cannot stall the batch
# (a 100k-char term took seconds in fuzzy matching). Legitimate names,
# paths and IDs are far below these bounds.
MAX_ARG_CHARS = 4096
MAX_JOB_CHARS = 16384
MAX_JOB_ARGS = 64


class QueryOptionError(ValueError):
    """Only fixed query hints are safe to return. Argparse may echo user input."""


def _option_error(message):
    raise QueryOptionError(message)


def _parse(archive, job, arguments):
    # Argparse diagnostics may echo input, so only fixed hints cross this boundary.
    invalid = "查询参数无效，请单独运行该子查询核对参数"
    if (not isinstance(job, list) or not job or len(job) > MAX_JOB_ARGS or
            not all(isinstance(v, str) and "\x00" not in v for v in job)):
        return None, invalid
    if (any(len(v) > MAX_ARG_CHARS for v in job)
            or sum(len(v) for v in job) > MAX_JOB_CHARS):
        return None, (f"单条子查询过长（每参数最多 {MAX_ARG_CHARS} 字符、"
                      f"整条最多 {MAX_JOB_CHARS} 字符），请只传名称、路径或 ID，"
                      "不要粘贴大段文本")
    # An argparse error or --help must not write into the JSON result stream.
    try:
        # JSON strings may contain isolated UTF-16 surrogates.
        for value in job:
            value.encode("utf-8")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            args = arguments([str(archive), *job], option_error=_option_error)
        return (args, None) if args.command != "batch" else (None, "子查询不能为 batch")
    except QueryOptionError as exc:
        return None, str(exc)
    except (SystemExit, ValueError):
        return None, invalid


def run_batch(archive, stream, arguments, query):
    results = []
    coverage = {"opened": 0, "read_bytes": 0, "next_request": None}
    out = {"status": "error", "results": results, "coverage": coverage}
    try:
        raw = stream.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            return dict(out, error="批量请求超过 1 MiB，请拆分输入")
        jobs = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(jobs, list) or not jobs:
            return dict(out, error="请提供至少 1 条查询的 JSON 数组")
    except (ValueError, RecursionError, OSError):
        return dict(out, error="无法读取 UTF-8 JSON 批量请求")

    coverage["requests"] = len(jobs)
    # Over-limit batches run the first page and report where to resume
    # instead of rejecting everything: resend jobs[next_request:] next.
    deferred = len(jobs) > MAX_REQUESTS
    if deferred:
        jobs = jobs[:MAX_REQUESTS]
    # Reserve space for the envelope, delimiters and any continuation message.
    remaining = MAX_OUTPUT_BYTES - 512
    try:
        with Project(archive) as project:
            for job in jobs:
                args, error = _parse(archive, job, arguments)
                if args is None:
                    result = {"status": "error", "error": error}
                else:
                    result = query(args).run(project=project)
                remaining -= len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8"))
                if remaining < 0:
                    coverage["next_request"] = len(results)
                    out["error"] = "批量输出超限，请从 next_request（从 0 起）单查或减少 --limit、--chars"
                    break
                results.append(result)
            coverage.update(opened=len(project.total_reads), read_bytes=sum(project.total_reads.values()))
    except (OSError, ValueError, RecursionError):
        return dict(out, error="工程或批量结果无法读取，请检查输入并单独查询")

    if deferred and coverage["next_request"] is None:
        coverage["next_request"] = len(results)
        out["error"] = (f"单批最多执行 {MAX_REQUESTS} 条，已执行前 {len(results)} 条，"
                        "请从 coverage.next_request（从 0 起）续传剩余查询")
    coverage["returned_requests"] = len(results)
    states = {item["status"] for item in results}
    if coverage["next_request"] is not None:
        out["status"] = "partial"
    elif states <= {"complete", "not_found", "empty"}:
        out["status"] = "complete"
    elif states != {"error"}:
        out["status"] = "partial"
    return out
