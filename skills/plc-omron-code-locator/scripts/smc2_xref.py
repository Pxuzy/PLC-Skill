"""Cross-reference by spelling. Report source roles, never infer symbol binding."""
from argparse import Namespace
from collections import Counter
import re


# Only generated field paths can identify a source operand; a label is not a use.
_FIELD = re.compile(r"CLs\[([0-9]{1,6})\](?:\.(In|Out)\[([0-9]{1,6})\])?\.Var")
_ASSIGN = re.compile(r"(\w+)\s*:=")
_OPERAND = re.compile(r"\s*(\w+)(?:\[\d+\])*\s*")


def ladder_context(row, field):
    """Called while search_rows still has the containing segment in memory."""
    found = _FIELD.fullmatch(field)
    if not found or int(found[1]) >= len(row["CLs"]):
        return {}
    node = row["CLs"][int(found[1])]
    typ = node.get("__type")
    if typ not in ("FB", "F", "LD", "ST") or (found[2] and typ not in ("FB", "F")):
        return {}
    context = {"element": typ}
    if typ in ("FB", "F"):
        context["name"] = node.get("Name")
    if typ == "FB":
        context["instance"] = node.get("Var")
    if found[2]:
        pins, index = node.get(found[2]), int(found[3])
        if not isinstance(pins, list) or index >= len(pins) or not isinstance(pins[index], dict):
            return {}
        pin = pins[index]
        context.update(direction=found[2], pin=pin.get("Arg"))
        if isinstance(pin.get("IO"), bool):
            context["io"] = pin["IO"]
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
    if data["field"] == "CMT":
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
    return {
        "query": meta,
        "status": status, "declarations": declarations, "references": references,
        "coverage": {"opened": len(reads), "read_bytes": sum(reads.values()),
                     "search_complete": searched, "truncated": clipped,
                     "result_complete": all(p["coverage"]["result_complete"] for p in parts),
                     "returned_roles": dict(roles), "binding": "unverified"},
    }
