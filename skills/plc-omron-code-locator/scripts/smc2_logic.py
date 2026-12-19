"""Bounded candidate circuits for plain contact/coil rungs; never a wiring assertion."""

from collections import defaultdict
import re


# Literal variable references only. Do not interpolate arbitrary expressions into ST.
_VAR = re.compile(r"(?:[^\W\d]\w*(?:\[\d+\])?)(?:\.[^\W\d]\w*(?:\[\d+\])?)*")
_KEYS = {"LD": {"Var", "Not"}, "HL": set(), "ST": {"Var"}}
_COMMON = {"__type", "Ix", "X", "Y"}
_MAX_ITEMS = 80
_MAX_EXPR = 2048


def _reject(reason):
    return {"status": "unverified", "topology": "unverified", "reason": reason, "expression": None}


def _compact(cells, lines, row):
    """Recognize only the observed single-column layout with omitted axes."""
    height = len(cells) - 1
    if not (height in (1, 2, 3) and len(lines) == height - 1
            and row.get("LRI") == len(cells) and row.get("RRI") == len(cells) + 1):
        return False
    for y, item in enumerate(cells[:-1]):
        if item["__type"] != "LD" or "X" in item or item.get("Y") != (y or None):
            return False
    return (cells[-1]["__type"] == "ST" and cells[-1].get("X") == 1 and "Y" not in cells[-1]
            and all(v.get("X") == 1 and v.get("Y") == (y or None) for y, v in enumerate(lines)))


def analyze_segment(row: dict) -> dict:
    """Trace single-output LD/HL/ST grid candidates, retaining source-array indices."""
    cells, lines = row.get("CLs"), row.get("VLs", [])
    if not isinstance(cells, list) or not cells or not isinstance(lines, list):
        return _reject("缺少有效的 CLs 或 VLs")
    if len(cells) + len(lines) > _MAX_ITEMS:
        return _reject("段超出候选分析上限")
    if row.keys() - {"CLs", "VLs", "LRI", "RRI", "CMT", "location", "segment"}:
        return _reject("存在未识别的段字段")
    for name in ("LRI", "RRI"):
        if name in row and (type(row[name]) is not int or row[name] < 0):
            return _reject("母线字段无效")
    if "LRI" in row and row["LRI"] == row.get("RRI"):
        return _reject("母线字段冲突")

    missing = []
    for key, items in (("CLs", cells), ("VLs", lines)):
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return _reject("图元格式无效")
            path = f"{key}[{i}]"
            for k in ("X", "Y", "Ix"):
                if k in item and (type(item[k]) is not int or not 0 <= item[k] < 1_000_000):
                    return _reject(f"{path}.{k} 无效")
                if k != "Ix" and k not in item:
                    missing.append(f"{path}.{k}")
            if key == "VLs":
                if item.keys() - {"Ix", "X", "Y"}:
                    return _reject(f"{path} 存在未知竖线字段")
                continue
            typ = item.get("__type")
            if not isinstance(typ, str) or typ not in _KEYS or item.keys() - _COMMON - _KEYS[typ]:
                return _reject(f"{path} 非普通触点、横线或线圈，或含特殊标记")
            if "Not" in item and type(item["Not"]) is not bool:
                return _reject(f"{path}.Not 非布尔值")
            if typ != "HL":
                var = item.get("Var")
                if (not isinstance(var, str) or len(var) > 128 or not _VAR.fullmatch(var)
                        or var.upper() in {"TRUE", "FALSE", "AND", "OR", "NOT", "XOR"}):
                    return _reject(f"{path}.Var 不是简单标识符")

    assumptions = ["假设 X/Y 为单位网格，横向自左向右，首列从左母线供电，VLs 向下连接相邻行"]
    if missing:
        if not _compact(cells, lines, row):
            return _reject("坐标不完整且不符合已观察到的单列触点模式")
        assumptions.append("仅按单列模式假设省略的 X 为触点列、Y 为首行，未补写原坐标")

    # Collapse each contiguous vertical run into a junction. A vertical end must
    # touch a cell: a dangling line must not silently create a new path.
    links = {(v["X"], v.get("Y", 0)) for v in lines}
    if len(links) != len(lines):
        return _reject("竖线重复")

    def junction(x, y):
        while (x, y - 1) in links:
            y -= 1
        return x, y

    grid, points, edges = {}, set(), []
    for i, cell in enumerate(cells):
        x, y = cell.get("X", 0), cell.get("Y", 0)
        if (x, y) in grid:
            return _reject("横向元件坐标重叠")
        grid[x, y] = i
        points.update(((x, y), (x + 1, y)))
        edges.append({"field": f"CLs[{i}]", "from": [x, y], "to": [x + 1, y]})
    for i, line in enumerate(lines):
        x, y = line["X"], line.get("Y", 0)
        if ((x, y) not in points and (x, y - 1) not in links or
                (x, y + 1) not in points and (x, y + 1) not in links):
            return _reject("竖线端点悬空")
        edges.append({"field": f"VLs[{i}]", "from": [x, y], "to": [x, y + 1]})

    # Column order gives a DAG. Every non-rail junction needs a predecessor,
    # every non-output needs a successor. Limit expansion before a fan-out.
    pending = defaultdict(list)
    left = min(x for x, y in grid)
    right = max(x for x, y in grid)
    if left != 0 or any(x <= left or x > right for x, y in links):
        return _reject("左母线或竖线边界不明")
    output = None
    for x, y in sorted(grid):
        cell = cells[grid[x, y]]
        typ = cell["__type"]
        if x == left:
            expr = ""
        else:
            before = pending.get(junction(x, y))
            if not before:
                return _reject("分支缺少输入或中间存在缺口")
            if len(before) > 1 and not all(before):
                return _reject("存在无触点的直通旁路")
            if sum(map(len, before)) + 4 * len(before) > _MAX_EXPR:
                return _reject("候选表达式超出上限")
            expr = before[0] if len(before) == 1 else "(" + " OR ".join(before) + ")"
        if typ == "ST":
            if not expr or x != right or output is not None:
                return _reject("不是单一末端线圈")
            output = f"{cell['Var']} := {expr};"
            continue
        if typ == "LD":
            term = ("NOT " if cell.get("Not") else "") + cell["Var"]
            expr = term if not expr else f"({expr} AND {term})"
        pending[junction(x + 1, y)].append(expr)
    if not output:
        return _reject("缺少普通触点或输出线圈")
    if len(output) > _MAX_EXPR:
        return _reject("候选表达式超出上限")
    if pending.keys() - {junction(x, y) for x, y in grid}:
        return _reject("存在未接至输出的支路")
    return {"status": "candidate", "topology": "unverified", "expression": output,
            "assumptions": assumptions, "missing_coordinates": missing, "edges": edges}
