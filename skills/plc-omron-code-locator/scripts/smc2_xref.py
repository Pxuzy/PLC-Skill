"""Cross-reference by spelling. Report source roles, never infer symbol binding."""
from argparse import Namespace
from collections import Counter
import re


_ASSIGN = re.compile(r"(\w+)\s*:=")
_OPERAND = re.compile(r"\s*(\w+)(?:\[\d+\])*\s*")


def _array_item(items, index):
    if isinstance(items, list) and type(index) is int and 0 <= index < len(items):
        item = items[index]
        if isinstance(item, dict):
            return item
    return {}


def ladder_context(row, path):
    """Use the actual sequence of keys and indices, never the display path."""
    if (not isinstance(path, (tuple, list)) or len(path) not in (3, 5)
            or path[0] != "CLs" or path[-1] != "Var"):
        return {}
    node = _array_item(row.get("CLs"), path[1])
    typ = node.get("__type")
    if typ not in ("FB", "F", "LD", "ST"):
        return {}
    context = {"element": typ}
    if typ in ("FB", "F"):
        context["name"] = node.get("Name")
    if typ == "FB":
        context["instance"] = node.get("Var")
    if len(path) == 5:
        direction = path[2]
        if typ not in ("FB", "F") or direction not in ("In", "Out"):
            return {}
        pin = _array_item(node.get(direction), path[3])
        if not isinstance(pin.get("Var"), str):
            return {}
        context.update(direction=direction, pin=pin.get("Arg"))
        if isinstance(pin.get("IO"), bool):
            context["io"] = pin["IO"]
    elif not isinstance(node.get("Var"), str):
        return {}
    # Don't duplicate arbitrary untrusted JSON or an entire long field per hit.
    for key, value in tuple(context.items()):
        if key != "io" and (not isinstance(value, str) or len(value) > 256):
            del context[key]
            if value is not None:
                context["omitted"] = True
    return context


def _role(data, hit):
    kind = hit["kind"]
    if kind == "code":
        # Same-line, simple LHS only: a named argument "f(x := ...)" isn't proof
        # of a write to x. Do not infer direction from clipped code.
        if not data.get("truncated"):
            text, start = data["text"], hit["column"] - 1
            name = _ASSIGN.match(text, start)
            if name and name[1].casefold() == hit["term"]:
                prefix = text[:start].rstrip()
                if not prefix or prefix.endswith(";"):
                    return "assignment_candidate"
        return "code"
    if kind != "field":
        return kind
    if data.get("field_path") == ["CMT"]:
        return "comment"
    ctx = data.get("context", {})
    if ctx.get("direction"):
        if ctx.get("io") is True:
            return "inout_pin"
        return "input_pin" if ctx["direction"] == "In" else "output_pin"
    # A symbol used as an index in Out[i] isn't itself the destination coil.
    operand = _OPERAND.fullmatch(data["text"])
    if data.get("truncated") or not operand or operand[1].casefold() != hit["term"]:
        return "field"
    return {"LD": "contact", "ST": "coil", "FB": "instance"}.get(ctx.get("element"), "field")


def classify(data):
    """Classify the visible source before accounting for its serialized size."""
    for hit in data.get("occurrences", ()):
        hit["role"] = _role(data, hit)


def xref(args, project, query):
    """Keep var/text coverage, paging and ambiguity independent under one OEM."""
    def run(command):
        child = Namespace(**vars(args))
        child.command = command
        child.name_only = command == "var"
        child.whole_word = child.xref = command == "text"
        result = query(child).run(project=project)
        result["query"].pop("xref", None)
        reads.update(project.read_bytes)
        return result

    reads = {}
    declarations = run("var")
    references = run("text")
    roles = Counter(hit["role"] for row in references["matches"]
                    for hit in row.get("data", {}).get("occurrences", ()))

    parts = (declarations, references)
    states = {p["status"] for p in parts}
    searched = all(p["coverage"]["search_complete"] for p in parts)
    clipped = any(p["coverage"]["truncated"] for p in parts)
    if len(states) == 1:
        status = declarations["status"]
    elif states <= {"complete", "not_found", "empty"} and searched and not clipped:
        status = "complete" if "complete" in states else "not_found"
    else:
        status = "partial"
    meta = {**vars(args), "archive": declarations["query"]["archive"]}
    meta.pop("export", None)
    # Top-level summary so a weak agent reading only the envelope does not
    # mistake the absent top-level matches list for "not found"; the real
    # records stay in declarations/references.
    def side(part):
        cov = part["coverage"]
        return {"status": part["status"],
                "total_matches": cov.get("total_matches", len(part["matches"])),
                "returned": cov.get("returned", len(part["matches"]))}
    sides = (side(declarations), side(references))
    summary = {"declarations": sides[0], "references": sides[1],
               "total_matches": sum(s["total_matches"] for s in sides),
               "returned": sum(s["returned"] for s in sides)}
    return {
        "query": meta,
        "status": status,
        "summary": summary,
        "partial_reasons": list(dict.fromkeys(
            reason for part in parts for reason in part.get("partial_reasons", []))),
        "declarations": declarations, "references": references,
        "coverage": {"opened": len(reads), "read_bytes": sum(reads.values()),
                     "total_matches": summary["total_matches"],
                     "returned": summary["returned"],
                     "search_complete": searched, "truncated": clipped,
                     "result_complete": all(p["coverage"]["result_complete"] for p in parts),
                     "returned_roles": dict(roles), "binding": "unverified"},
    }
