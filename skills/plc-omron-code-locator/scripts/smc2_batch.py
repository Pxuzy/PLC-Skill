"""Run a bounded list of queries against one open project."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json

from smc2_index import Project


MAX_INPUT_BYTES = 1024**2
MAX_OUTPUT_BYTES = 16 * 1024**2
MAX_REQUESTS = 32


class QueryOptionError(ValueError):
    """Only fixed query hints are safe to return. Argparse may echo user input."""


def _option_error(message):
    raise QueryOptionError(message)


def _parse(archive, job, arguments):
    invalid = "查询参数无效，子查询不能为 batch"
    if (not isinstance(job, list) or not job or
            not all(isinstance(v, str) and "\x00" not in v for v in job)):
        return None, invalid
    # An argparse error or --help must not write into the JSON result stream.
    try:
        # JSON strings may contain isolated UTF-16 surrogates.
        for value in job:
            value.encode("utf-8")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            args = arguments([str(archive), *job], option_error=_option_error)
        return (args, None) if args.command != "batch" else (None, invalid)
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
        if not isinstance(jobs, list) or not 1 <= len(jobs) <= MAX_REQUESTS:
            return dict(out, error="请提供 1 至 32 条查询的 JSON 数组")
    except (ValueError, RecursionError, OSError):
        return dict(out, error="无法读取 UTF-8 JSON 批量请求")

    coverage["requests"] = len(jobs)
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

    states = {item["status"] for item in results}
    if coverage["next_request"] is not None:
        out["status"] = "partial"
    elif states <= {"complete", "not_found", "empty"}:
        out["status"] = "complete"
    elif states != {"error"}:
        out["status"] = "partial"
    return out
