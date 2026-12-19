"""核对完整 ladder --logic --full 导出与独立抄录的 Sysmac Studio 通流连接。

actual.json --template 输出不含预测的空表；actual.json reference.json 逐段核对。
这里只比较连接和末端，不验证基准来源真伪、引脚值、求值或时序，不修改查询结果。
"""

import argparse
from collections import Counter
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


class Invalid(ValueError):
    """Only fixed diagnostics may appear on stdout, never project identifiers."""


def check(ok, reason="JSON 结构或字段无效"):
    if not ok:
        raise Invalid(reason)


def unique_keys(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "JSON 键重复")
    return obj


def read_json(path):
    limit = 20 * 1024**2
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    check(len(data) <= limit, "文件超限，请按程序体核对")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_keys)


def connections(inputs, terminals, size):
    """Topology uses original CLs indexes. Empty inputs mean the left rail."""
    check(isinstance(inputs, list) and len(inputs) == size > 0 and terminals,
          "需要逐元件填写直接上游及末端")

    def indexes(values):
        check(isinstance(values, list) and all(type(v) is int and 0 <= v < size for v in values)
              and len(set(values)) == len(values), "元件下标重复、越界或无效")
        return set(values)

    parents = [indexes(values) for values in inputs]
    try:
        TopologicalSorter(dict(enumerate(parents))).prepare()
    except CycleError:
        raise Invalid("直接通流上游形成环路") from None
    return parents, indexes(terminals)


def candidate(network, size):
    if network["status"] == "unverified":
        return None
    nodes = network["nodes"]
    check(network["status"] == "candidate" and isinstance(nodes, list) and len(nodes) == size,
          "候选图元数量或状态异常")
    positions = {f"CLs[{i}]": i for i in range(size)}
    inputs = [None] * size
    for node in nodes:
        idx = positions[node["field"]]
        check(inputs[idx] is None and isinstance(node["inputs"], list), "候选图元重复或输入无效")
        inputs[idx] = [positions[parent] for parent in node["inputs"]]
    check(isinstance(network["terminals"], list))
    return connections(inputs, [positions[field] for field in network["terminals"]], size)


def segments(actual):
    query, cov, rows = actual["query"], actual["coverage"], actual["matches"]
    check(query["command"] == "ladder" and query["logic"] is True and query["full"] is True
          and query["offset"] == 0 and actual["status"] == "complete" and cov["result_complete"] is True
          and not (cov["truncated"] or cov["issues"] or cov["skipped"] or cov["offset"])
          and not any(cov.get(k) for k in ("evidence_truncated", "skipped_truncated", "has_more",
                                            "output_limited", "next_offset", "truncated_records"))
          and isinstance(rows, list) and len(rows) == cov["returned"] == cov["total_matches"] > 0,
          "请提供完整、非空且无缺口的 ladder --logic --full JSON")
    # Reconcile the expected member/segment set against evidence, not just matches.
    expected = {}
    for entry in actual["evidence"]:
        name, count = entry["member"], entry["records"]
        check(entry["format"] == "ladder" and name not in expected and type(count) is int and count > 0)
        expected[name] = count
    check(cov["target_entities"] == len(expected), "目标程序体与成员证据数量不符")
    target = query["segment"]
    check(target is None or (type(target) is int and target > 0))
    check(sum(count if target is None else int(target <= count) for count in expected.values()) == len(rows),
          "证据与段数不符")
    found = {}
    for m in rows:
        name, number, data = m["member"], m["segment"], m["data"]
        check(m["format"] == "ladder" and m["data_truncated"] is False
              and isinstance(data["CLs"], list) and isinstance(name, str) and name
              and type(number) is int and 0 < number <= expected[name] and target in (None, number),
              "段号、成员或原段异常")
        key = sha256(name.encode()).hexdigest(), number
        check(key not in found, "实际结果存在重复段")
        raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        size = len(data["CLs"])
        found[key] = sha256(raw.encode()).hexdigest(), size, candidate(m["logic"]["network"], size)
    counts = Counter("candidate" if graph else "unverified" for _, _, graph in found.values())
    check(dict(counts) == cov["network"], "候选统计与逐段结果不符")
    return found


def template(found):
    # Never prefill the answer. Same order as the exported matches.
    return {"source": None, "segments": [
        {"member_sha256": member, "segment": number, "data_sha256": digest,
         "inputs": None, "terminals": None}
        for (member, number), (digest, _, _) in found.items()]}


def compare(found, reference):
    check(set(reference) == {"source", "segments"} and reference["source"] in (None, "sysmac-studio")
          and isinstance(reference["segments"], list), "基准格式或来源声明不符")
    refs = {}
    for i, row in enumerate(reference["segments"], 1):
        check(set(row) == {"member_sha256", "segment", "data_sha256", "inputs", "terminals"})
        key = row["member_sha256"], row["segment"]
        digest = row["data_sha256"]
        check(type(key[1]) is int and key[1] > 0 and all(re.fullmatch("[a-f0-9]{64}", s)
                                                        for s in (key[0], digest)))
        check(key not in refs, "基准存在重复段")
        graph = None
        if row["inputs"] is not None or row["terminals"] is not None:
            check(reference["source"] == "sysmac-studio", "请先独立核对并声明基准来源")
            graph = connections(row["inputs"], row["terminals"], len(row["inputs"]))
        refs[key] = i, digest, graph

    details = []
    for i, (key, (digest, size, graph)) in enumerate(found.items(), 1):
        j, expected_digest, expected = refs.pop(key, (None, None, None))
        detail = {"actual": i, "reference": j, "network": "candidate" if graph else "unverified"}
        if j is None:
            state = "missing"
        elif digest != expected_digest:
            state = "stale"
        elif expected is None:
            state = "pending"
        elif graph is None:
            state = "unverified"
        elif graph != expected:
            state = "mismatch"
            detail["inputs_differ"] = [k for k in range(max(size, len(expected[0])))
                                       if k >= min(size, len(expected[0])) or graph[0][k] != expected[0][k]]
            detail["terminals_differ"] = graph[1] != expected[1]
        else:
            state = "matched"
        details.append(dict(detail, status=state))
    details.extend({"actual": None, "reference": j, "status": "extra"} for j, _, _ in refs.values())
    counts = Counter(d["status"] for d in details)
    matched = counts["matched"] == len(details) > 0
    return {"status": "matched" if matched else "incomplete", "total": len(found),
            "network": Counter("candidate" if graph else "unverified" for _, _, graph in found.values()),
            "counts": counts, "details": details}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("actual", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--template", action="store_true")
    action.add_argument("reference", type=Path, nargs="?")
    args = parser.parse_args(argv)
    try:
        found = segments(read_json(args.actual))
        if args.template:
            print(json.dumps(template(found), indent=2))
            return 0
        result = compare(found, read_json(args.reference))
        print(json.dumps(result))
        return 0 if result["status"] == "matched" else 1
    except (KeyError, OSError, TypeError, ValueError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, Invalid) else "文件读取失败或 JSON 结构错误"
        print(json.dumps({"status": "invalid", "reason": reason}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
