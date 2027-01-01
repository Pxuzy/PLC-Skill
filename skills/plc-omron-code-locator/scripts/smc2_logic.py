"""Bounded ladder power-flow candidates. No execution, symbol binding or verified wiring."""

from collections import defaultdict
import re

from smc2_calls import describe_call


# Never interpolate arbitrary source text (including call arguments) into expressions.
_VAR = re.compile(r"(?:[^\W\d]\w*(?:\[\d+\])?)(?:\.[^\W\d]\w*(?:\[\d+\])?)*")
_KEYS = {"LD": {"Var", "Not"}, "HL": set(), "ST": {"Var", "S", "RS"}}
_COMMON = {"__type", "Ix", "X", "Y"}
_COILS = {"coil", "set", "reset"}
_ACTIONS = {"move", "arithmetic", "conversion", "user_block", "inline_st"}
_MAX_ITEMS = 80
_MAX_EXPR = 2048


def unverified(reason):
    return {"status": "unverified", "topology": "unverified", "reason": reason, "expression": None,
            "network": {"status": "unverified", "reason": reason}}


def _compact(cells, lines, row):
    """Legacy single-column layout: up to three contacts and one ordinary coil."""
    height = len(cells) - 1
    if not (height in (1, 2, 3) and len(lines) == height - 1
            and row.get("LRI") == len(cells) and row.get("RRI") == len(cells) + 1):
        return False
    for y, item in enumerate(cells[:-1]):
        if item["__type"] != "LD" or "X" in item or item.get("Y") != (y or None):
            return False
    return (cells[-1]["__type"] == "ST" and not {"S", "RS"}.intersection(cells[-1])
            and cells[-1].get("X") == 1 and "Y" not in cells[-1]
            and all(v.get("X") == 1 and v.get("Y") == (y or None) for y, v in enumerate(lines)))


def _check_indices(cells, lines, row, missing):
    """Validate stated indices even on full grids. Only infer zeros on known layouts."""
    indexed = [c for c in cells if c["__type"] != "HL"]
    indexed.extend(p for c in cells for side in ("In", "Out")
                   for p in c.get(side, []) if p["__type"] == "PRM")
    if not any("Ix" in obj for obj in indexed + lines) and _compact(cells, lines, row):
        return "按单列触点模式假设省略的 X/Y 为零"
    if any(c["__type"] == "HL" and "Ix" in c for c in cells):
        raise ValueError("横线索引不符合已知布局")
    count = len(indexed)
    for key, expected in (("LRI", count), ("RRI", count + 1)):
        if (missing or key in row) and row.get(key) != expected:
            raise ValueError("图元与参数数量不符合母线索引")
    indices = [obj.get("Ix", 0) for obj in indexed if missing or "Ix" in obj]
    if len(set(indices)) != len(indices) or any(i >= count for i in indices):
        raise ValueError("图元与参数索引重复或越界")
    # Each continuous vertical run occupies one index, not one index per piece.
    runs = []
    previous = None
    for v in sorted(lines, key=lambda a: (a.get("X", 0), a.get("Y", 0))):
        x, y, ix = v.get("X"), v.get("Y", 0), v.get("Ix")
        if x is None or (missing and ix is None):
            raise ValueError("竖线缺少列号或分组索引")
        if previous != (x, y - 1):
            runs.append(ix)
        elif ix != runs[-1]:
            raise ValueError("同一竖线分组的索引不一致")
        previous = (x, y)
    labels = [ix for ix in runs if ix is not None]
    if len(set(labels)) != len(labels) or any(not count + 2 <= i < count + 2 + len(runs) for i in labels):
        raise ValueError("竖线分组索引重复或越界")
    return "按图元、参数、母线及竖线分组的连续索引模式假设省略的 X/Y 为零"


def _node(cell, field):
    typ = cell.get("__type")
    if typ in ("F", "FB"):
        try:
            return describe_call(cell, field)
        except ValueError as exc:
            raise ValueError(f"{field} {exc}") from None
    if typ == "IST":
        # Inline ST box: report its presence and size only. The source text
        # itself stays in the raw segment; never interpolate it here.
        text = cell.get("TXT")
        if (cell.keys() - _COMMON - {"EID", "H", "W", "TXT"}
                or not isinstance(text, str) or len(text) > 200_000
                or any(k in cell and (type(cell[k]) not in (int, float) or cell[k] < 0)
                       for k in ("H", "W"))):
            raise ValueError(f"{field} 内联 ST 标记不明")
        return {"field": field, "kind": "inline_st", "lines": text.count("\n") + bool(text),
                "flow_out": field, "semantics": "unverified"}
    if not isinstance(typ, str) or typ not in _KEYS or cell.keys() - _COMMON - _KEYS[typ]:
        raise ValueError(f"{field} 存在未知图元或特殊标记")
    if typ == "HL":
        return {"field": field, "kind": "wire"}
    var = cell.get("Var")
    if (not isinstance(var, str) or len(var) > 128 or not _VAR.fullmatch(var)
            or var.upper() in {"TRUE", "FALSE", "AND", "OR", "NOT", "XOR"}):
        raise ValueError(f"{field}.Var 不是简单标识符")
    if any(type(cell[k]) is not bool for k in ("Not", "S", "RS") if k in cell):
        raise ValueError(f"{field} 触点或线圈标记非布尔值")
    if typ == "LD":
        return {"field": field, "kind": "contact", "var": var, "negated": cell.get("Not", False)}
    if cell.get("S") and cell.get("RS"):
        raise ValueError(f"{field} 线圈 S 与 RS 标记冲突")
    kind = "set" if cell.get("S") else "reset" if cell.get("RS") else "coil"
    return {"field": field, "kind": kind, "var": var}


def _layout(row):
    cells, lines = row.get("CLs"), row.get("VLs", [])
    if not isinstance(cells, list) or not cells or not isinstance(lines, list):
        raise ValueError("缺少有效的 CLs 或 VLs")
    if len(cells) + len(lines) > _MAX_ITEMS:
        raise ValueError("段超出候选分析上限")
    if row.keys() - {"CLs", "VLs", "LRI", "RRI", "CMT"}:
        raise ValueError("存在未识别的段字段")
    for name in ("LRI", "RRI"):
        if name in row and (type(row[name]) is not int or row[name] < 0):
            raise ValueError("母线字段无效")
    if "LRI" in row and row["LRI"] == row.get("RRI"):
        raise ValueError("母线字段冲突")

    missing, nodes = [], []
    for key, items in (("CLs", cells), ("VLs", lines)):
        for i, item in enumerate(items):
            path = f"{key}[{i}]"
            if not isinstance(item, dict):
                raise ValueError(f"{path} 图元格式无效")
            for k in ("X", "Y", "Ix"):
                if k in item and (type(item[k]) is not int or not 0 <= item[k] < 1_000_000):
                    raise ValueError(f"{path}.{k} 无效")
                if k != "Ix" and k not in item:
                    missing.append(f"{path}.{k}")
            if key == "VLs":
                if item.keys() - {"Ix", "X", "Y"}:
                    raise ValueError(f"{path} 存在未知竖线字段")
            else:
                nodes.append(_node(item, path))

    assumptions = ["假设 X/Y 为单位网格，横向自左向右，首列从左母线供电，VLs 向下连接相邻行"]
    convention = _check_indices(cells, lines, row, missing)
    if missing:
        assumptions.append(convention)
    if any("pins" in node for node in nodes):
        assumptions.append("仅按已知签名将 PF 视为通流端，PRM 为数据端；不模拟状态、求值、解释 PL 或推断执行顺序")
    if any(n["kind"] == "user_block" for n in nodes):
        assumptions.append("自定义/用户功能块只核实外部通流端与引脚证据，不推断内部逻辑及输出值；候选式中的调用行为假设标注")
    if any(n["kind"] == "inline_st" for n in nodes):
        assumptions.append("内联 ST 只标注位置与行数，正文见原始段 data，不在此复述或推断其执行条件")
    if any(n["kind"] in ("set", "reset") for n in nodes):
        assumptions.append("将 S/RS 分别视为置位/复位标记，不推断保持值或写入优先级")
    return cells, lines, nodes, missing, assumptions


def _geometry(cells, lines):
    """Build unit edges and collapse each connected vertical run into one junction."""
    links = {(v["X"], v.get("Y", 0)) for v in lines}
    if len(links) != len(lines):
        raise ValueError("竖线重复")

    def junction(x, y):
        while (x, y - 1) in links:
            y -= 1
        return x, y

    grid, points, edges = {}, set(), []
    for i, cell in enumerate(cells):
        x, y = cell.get("X", 0), cell.get("Y", 0)
        if (x, y) in grid:
            raise ValueError("横向元件坐标重叠")
        grid[x, y] = i
        points.update(((x, y), (x + 1, y)))
        edges.append({"field": f"CLs[{i}]", "from": [x, y], "to": [x + 1, y]})
    right = max(x for x, y in grid)
    if min(x for x, y in grid) != 0 or any(x <= 0 or x > right for x, y in links):
        raise ValueError("左母线或竖线边界不明")
    for i, line in enumerate(lines):
        x, y = line["X"], line.get("Y", 0)
        if ((x, y) not in points and (x, y - 1) not in links or
                (x, y + 1) not in points and (x, y + 1) not in links):
            raise ValueError("竖线端点悬空")
        edges.append({"field": f"VLs[{i}]", "from": [x, y], "to": [x, y + 1]})
    return grid, edges, junction


def _trace(cells, lines, nodes):
    grid, edges, junction = _geometry(cells, lines)
    right = max(x for x, y in grid)
    incoming, used = defaultdict(list), set()
    terminals = []
    # Column order is a graph traversal, not PLC scan order. Only PF outputs
    # propagate beyond a call; Q/ENO must not be replaced with the input.
    for x, y in sorted(grid):
        node = nodes[grid[x, y]]
        kind, field = node["kind"], node["field"]
        at = junction(x, y)
        before = incoming.get(at, [])
        if x and not before:
            raise ValueError(f"{field} 分支缺少输入或中间存在缺口")
        if before:
            used.add(at)
        node["inputs"] = [b["field"] for b in before]
        terms = [b["signal"] for b in before]
        if len(terms) > 1 and "TRUE" in terms:
            raise ValueError("存在无触点的直通旁路")
        if sum(map(len, terms)) + 4 * len(terms) > _MAX_EXPR:
            raise ValueError("候选表达式超出上限")
        condition = "(" + " OR ".join(terms) + ")" if len(terms) > 1 else (terms[0] if terms else "TRUE")
        node["condition"] = condition
        if kind in _COILS:
            if condition == "TRUE" or x != right:
                raise ValueError(f"{field} 缺少条件或线圈不在末列")
            terminals.append(field)
            continue
        if kind == "contact":
            term = ("NOT " if node["negated"] else "") + node["var"]
            signal = term if condition == "TRUE" else f"({condition} AND {term})"
        elif kind == "wire":
            signal = condition
        elif kind == "inline_st":
            signal = "@" + field
        else:
            signal = "@" + node["flow_out"]
        if len(signal) > _MAX_EXPR:
            raise ValueError("候选表达式超出上限")
        node["signal"] = signal
        incoming[junction(x + 1, y)].append(node)

    if any(junction(v["X"], v.get("Y", 0)) not in used for v in lines):
        raise ValueError("竖线未连接有效的输入与输出")
    # A shorter action branch may have trailing horizontal padding to the
    # right rail. A contact, comparison or free wire alone is not an action.
    for at in sorted(incoming.keys() - used):
        end = incoming[at]
        if len(end) != 1 or at[0] != right + 1:
            raise ValueError("存在未接至输出的支路")
        x, y = at
        last = end[0]
        while last["kind"] == "wire" and x > 1:
            x -= 1
            if len(last["inputs"]) != 1 or (x - 1, y) not in grid:
                raise ValueError("末端横线归属不明")
            last = nodes[grid[x - 1, y]]
        if last["kind"] not in _ACTIONS:
            raise ValueError("缺少可确认的末端指令或线圈")
        terminals.append(last["field"])
    return edges, terminals


def analyze_segment(row: dict) -> dict:
    """Report wiring candidates separately from the stricter, plain-coil ST subset."""
    try:
        cells, lines, nodes, missing, assumptions = _layout(row)
        edges, terminals = _trace(cells, lines, nodes)
    except ValueError as exc:
        return unverified(str(exc))

    network = {"status": "candidate", "assumptions": assumptions, "missing_coordinates": missing,
               "nodes": nodes, "edges": edges, "terminals": terminals}
    output = _candidate_expression(nodes, terminals)
    if output is None or len(output) > _MAX_EXPR:
        return {"status": "unverified", "topology": "unverified", "expression": None,
                "reason": "仅提供候选通流网络，候选式超出上限或含无法标注的终端", "network": network}
    return {"status": "candidate", "topology": "unverified", "expression": output,
            "assumptions": assumptions, "missing_coordinates": missing, "edges": edges, "network": network}


_SAFE_VALUE = re.compile(r"(?:[A-Za-z_]\w*(?:\[\d+\])?(?:\.[A-Za-z_]\w*(?:\[\d+\])?)*"
                         r"|[A-Z]+#[-+\w.:]+|-?\d+(?:\.\d+)?|TRUE|FALSE)")


def _pin_text(pin):
    value = pin.get("value", "")
    shown = value if value and _SAFE_VALUE.fullmatch(value) else f"@{pin['field']}"
    return f"{pin['arg']}:={shown}" if pin["direction"] == "In" else f"{pin['arg']}=>{shown}"


def _candidate_expression(nodes, terminals):
    """Assumption-labelled candidate statements, never verified ST.

    Plain single-coil rungs keep the exact ``Out := condition;`` form.
    Call/inline/set/reset/multi-output rungs get one statement per terminal
    plus a labelled call summary (pin conditions listed, semantics
    unverified), so complex segments still yield a readable candidate.
    """
    coils = [n for n in nodes if n["kind"] == "coil"]
    if len(coils) == 1 and all(n["kind"] in ("contact", "wire", "coil") for n in nodes):
        return f"{coils[0]['var']} := {coils[0]['condition']};"
    by_field = {n["field"]: n for n in nodes}
    lines = []
    for node in nodes:
        if "pins" in node:
            ins = [p for p in node["pins"] if p["direction"] == "In" and p["type"] == "PRM"]
            outs = [p for p in node["pins"] if p["direction"] == "Out" and p["type"] == "PRM"]
            flow_in = next(p["arg"] for p in node["pins"] if p["direction"] == "In")
            flow_out = next(p["arg"] for p in node["pins"] if p["direction"] == "Out")
            who = node.get("instance") or node["field"]
            lines.append(
                f"(* candidate call {node['name']} instance {who} at {node['field']}: "
                f"flow {flow_in} <- {node['condition']}, flow {flow_out} -> @{node['flow_out']}; "
                f"inputs {', '.join(map(_pin_text, ins)) or '-'}; "
                f"outputs {', '.join(map(_pin_text, outs)) or '-'}; semantics unverified *)")
        elif node["kind"] == "inline_st":
            lines.append(f"(* candidate inline ST at {node['field']}: {node['lines']} lines, "
                         f"upstream {node['condition']}; text in raw data, semantics unverified *)")
    for field in terminals:
        node = by_field[field]
        if node["kind"] == "coil":
            lines.append(f"{node['var']} := {node['condition']};")
        elif node["kind"] in ("set", "reset"):
            lines.append(f"(* {node['kind']} *) {node['var']} := {node['condition']};")
        elif "pins" not in node and node["kind"] != "inline_st":
            lines.append(f"(* terminal {node['kind']} at {field}: condition {node['condition']} *)")
    return "\n".join(lines) or None
