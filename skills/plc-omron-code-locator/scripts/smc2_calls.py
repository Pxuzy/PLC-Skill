"""Recognize a small set of ladder pin layouts. No execution or symbol binding."""

import re


# First pin on each side is PF (power flow), all remaining pins must be PRM.
# An empty Arg is significant: e.g. ADD's unnamed result is not its ENO.
_LAYOUTS = {
    "comparison": ("F", ("EN", "IN1", "IN2"), ("",)),
    "move": ("F", ("EN", "IN"), ("ENO", "OUT")),
    "arithmetic": ("F", ("EN", "IN1", "IN2"), ("ENO", "")),
    "conversion": ("F", ("EN", "IN"), ("ENO", "")),
    "timer": ("FB", ("IN", "PT"), ("Q", "ET")),
    "edge": ("FB", ("CLK",), ("Q",)),
}
_KINDS = {
    **dict.fromkeys(("=", "<>", "<", ">", "<=", ">="), "comparison"),
    "MOVE": "move", "ADD": "arithmetic", "SUB": "arithmetic",
    **dict.fromkeys(("WORD_TO_INT", "WORD_TO_REAL", "REAL_TO_WORD", "INT_TO_WORD"), "conversion"),
    "TON": "timer", "TOF": "timer", "TP": "timer",
    "R_TRIG": "edge", "F_TRIG": "edge",
}
_INSTANCE = re.compile(r"[^\W\d]\w*(?:\[\d+\])?(?:\.[^\W\d]\w*(?:\[\d+\])?)*")
_COMMON = {"__type", "Ix", "Name", "In", "Out", "X", "Y"}
_PARAM = {"__type", "Arg", "Var", "Type", "Ix"}


def _text(value, limit=128):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())


def _index(value):
    return type(value) is int and 0 <= value < 1_000_000


def _pin(pin, field, direction, expected, flow, kind):
    if not isinstance(pin, dict) or pin.get("__type") != ("PF" if flow else "PRM"):
        raise ValueError("调用引脚类型不符")
    arg = pin.get("Arg")
    if not isinstance(arg, str) or len(arg) != len(expected) or not arg.isascii() or arg.upper() != expected:
        raise ValueError("调用引脚名称或顺序不符")
    result = {"field": field, "direction": direction, "arg": arg, "type": pin["__type"]}
    if flow:
        if pin.keys() != {"__type", "Arg"}:
            raise ValueError("通流引脚带有额外字段")
        return result
    custom = kind == "user_block"
    if pin.keys() - _PARAM - ({"IO"} if custom else set()) or not _index(pin.get("Ix", 0)):
        raise ValueError("参数引脚存在未知字段、双向标记或异常索引")
    if "IO" in pin:
        if pin["IO"] is not True:
            raise ValueError("双向引脚标记无效")
        result["io"] = True
    dtype, value = pin.get("Type"), pin.get("Var")
    if not _text(dtype) or (kind == "timer" and dtype.upper() != "TIME"):
        raise ValueError("参数引脚类型无效")
    # An unbound ET is recorded as the original empty string, never as zero.
    if not _text(value, 256) and not (value == "" and (custom or kind == "timer" and expected == "ET")):
        raise ValueError("参数引脚值缺失、异常或过长")
    return dict(result, value=value, data_type=dtype)


def _user_block(cell, field):
    """Opaque user FB: explicit PF flow pins; semantics stay unverified.

    Accepts both the namespace form (``\\Library\\Unit``, Enable/Status,
    mirrored IO pairs) and the plain user-FB form observed in real projects
    (identifier name, arbitrary first PF pin names, no IO pairs). Only the
    external pin evidence is reported; internal logic is never inferred.
    """
    name, instance = cell.get("Name"), cell.get("Var")
    named = _text(name, 256) and (name.isidentifier() or (
        name.startswith("\\\\") and all(s.isidentifier() for s in name[2:].split("\\"))))
    if (cell.keys() - _COMMON - {"Var", "UD"} or not named
            or (instance is not None and not (_text(instance) and _INSTANCE.fullmatch(instance)))
            or any(not _index(cell.get(k, 0)) for k in ("X", "Y", "Ix"))):
        raise ValueError("自定义块标记或实例不明")
    pins, sides = [], []
    for side in ("In", "Out"):
        items = cell.get(side)
        if not isinstance(items, list) or not 1 <= len(items) <= 64:
            raise ValueError("自定义块引脚数无效")
        named = {}
        for i, item in enumerate(items):
            arg = item.get("Arg") if isinstance(item, dict) else None
            if not _text(arg) or not arg.isascii() or not arg.isidentifier() or arg.upper() in named:
                raise ValueError("自定义块引脚名无效或重复")
            pin = _pin(item, f"{field}.{side}[{i}]", side, arg.upper(), not i, "user_block")
            pins.append(pin)
            named[arg.upper()] = pin
        sides.append(named)
    left, right = sides
    pairs = {k for side in sides for k, p in side.items() if p.get("io")}
    if (pairs != {k for k in pairs if k in left and k in right}
            or any(k in left and k in right and bool(left[k].get("io")) != bool(right[k].get("io"))
                   for k in left.keys() & right.keys())
            or any(not left[k].get("io") or not right[k].get("io") or not left[k]["value"]
                   or (left[k]["value"], left[k]["data_type"]) != (right[k]["value"], right[k]["data_type"])
                   for k in pairs)):
        raise ValueError("自定义块双向引脚未配对或值、类型冲突")
    return {"field": field, "kind": "user_block", "name": name, "instance": instance or None,
            "flow_in": f"{field}.In[0]", "flow_out": f"{field}.Out[0]", "pins": pins,
            "semantics": "unverified"}


def describe_call(cell, field):
    """Return source pin paths for one known signature or reject the whole call."""
    name = cell.get("Name") if isinstance(cell, dict) else None
    if isinstance(cell, dict) and cell.get("__type") == "FB" and cell.get("UD") is True:
        return _user_block(cell, field)
    kind = _KINDS.get(name.upper()) if _text(name, 16) and name.isascii() else None
    if not kind:
        raise ValueError("未识别的函数或功能块")
    typ, inputs, outputs = _LAYOUTS[kind]
    if cell.get("__type") != typ or cell.keys() - _COMMON - ({"Var"} if typ == "FB" else {"PL"}):
        raise ValueError("调用类型不符或存在未知字段")
    if any(not _index(cell[key]) for key in ("X", "Y", "Ix") if key in cell):
        raise ValueError("调用坐标或索引无效")
    if "PL" in cell and type(cell["PL"]) is not bool:
        raise ValueError("调用 PL 标记异常")
    call = {"field": field, "kind": kind, "name": name, "flow_in": f"{field}.In[0]",
            "flow_out": f"{field}.Out[0]", "pins": []}
    if typ == "FB":
        instance = cell.get("Var")
        if not _text(instance) or not _INSTANCE.fullmatch(instance):
            raise ValueError("功能块实例名缺失或格式异常")
        call["instance"] = instance
    if "PL" in cell:
        call["PL"] = cell["PL"]
    for direction, layout in (("In", inputs), ("Out", outputs)):
        pins = cell.get(direction)
        if not isinstance(pins, list) or len(pins) != len(layout):
            raise ValueError("调用引脚数量或结构不符")
        for index, arg in enumerate(layout):
            path = f"{field}.{direction}[{index}]"
            call["pins"].append(_pin(pins[index], path, direction, arg, index == 0, kind))
    if kind == "comparison":
        call["predicate"] = {"left": f"{field}.In[1]", "operator": name, "right": f"{field}.In[2]"}
    if kind == "conversion":
        types = [p["data_type"].upper() for p in call["pins"] if p["type"] == "PRM"]
        if types != name.upper().split("_TO_"):
            raise ValueError("转换指令与参数类型不符")
    return call
