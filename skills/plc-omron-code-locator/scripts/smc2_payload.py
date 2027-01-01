"""Read already size-limited SMC2 members. Never load vendor classes or follow references."""

import codecs
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter

NRBF_MAGIC = b"\x00\x01\x00\x00\x00\xff\xff\xff\xff"
_BOMS = ((codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
         (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"))
_SENSITIVE = re.compile(
    r"pass(?:word|phrase|wd)|pwd|token|secret|(?:api|private|access)[-_\s]*key|"
    r"connectionstring|certificate|密码|口令|私钥|密钥|令牌|证书", re.I)
_DEVICE_ID = re.compile(r"serial(?:number|no|id)?|macaddress|ipaddress|hostname|username|author", re.I)


def _decode(raw):
    for bom, name in _BOMS:
        if raw.startswith(bom):
            return raw[len(bom):].decode(name), name
    return raw.decode("utf-8-sig"), "utf-8"


class _Tree(ET.TreeBuilder):
    count = depth = 0

    def doctype(self, name, pubid, system):
        raise ValueError("XML 禁用 DTD 和实体声明")

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        # Node cap bounds tree memory during parsing (checked incrementally,
        # before the tree is complete); sized so a 100k-entity OEM with
        # wrapper elements still parses.
        if self.depth > 128 or self.count > 400_000:
            raise ValueError("XML 层数或节点数超限")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _xml(text, encoding=None):
    # Do not let the XML driver auto-detect unmarked UTF-16/32.
    if "\0" in text:
        raise ValueError("XML 含 NUL 或缺少编码 BOM")
    text = text.lstrip(" \t\r\n")
    declaration = re.match(r"""<\?xml\s[^?]*?\bencoding\s*=\s*["']([^"']+)""", text)
    if declaration and encoding:
        name = declaration[1].lower().replace("-", "")
        base = encoding.removesuffix("-le").removesuffix("-be")
        if name not in (encoding.replace("-", ""), base.replace("-", "")):
            raise ValueError("XML 声明与 UTF-8 或带 BOM 的 UTF-16/32 编码不符")
    try:
        return ET.fromstring(text, parser=ET.XMLParser(target=_Tree()))
    except ET.ParseError as exc:
        raise ValueError(f"XML 解析失败 {exc}") from exc


def safe_xml(raw: bytes) -> ET.Element:
    """Return a tree or raise ValueError, including on invalid bytes or DTDs."""
    return _xml(*_decode(raw))


def _local(name):
    return name.rsplit("}", 1)[-1]


def _sensitive(field, value, device):
    if _SENSITIVE.search(field):
        return True
    if not device:
        return False
    name = re.sub(r"[-_.\s]", "", field)
    return bool(_DEVICE_ID.search(name)) or (name.casefold() == "address" and any(c in value for c in ".:"))


def _redact(node, inherited=False, *, device=False):
    sensitive = inherited or _sensitive(_local(node.tag), node.text or "", device) or any(
        _local(k).lower() in ("key", "name") and _sensitive(v, node.get("value") or node.text or "", device)
        for k, v in node.items())
    changed = False
    for key, value in node.items():
        if sensitive or (value and _sensitive(_local(key), value, device)):
            node.set(key, "[redacted]")
            changed = True
    if sensitive and node.text:
        node.text = "[redacted]"
        changed = True
    if inherited and node.tail:
        node.tail = "[redacted]"
        changed = True
    for child in node:
        changed |= _redact(child, sensitive, device=device)
    return changed


def _walk(node, path="", index=1):
    path += f"/{_local(node.tag)}[{index}]"
    if len(path) > 4096:
        raise ValueError("XML 路径过长")
    yield node, path
    if _local(node.tag) == "EncryptedFile":
        return
    counts = Counter()
    for child in node:
        tag = _local(child.tag)
        counts[tag] += 1
        yield from _walk(child, path, counts[tag])


def _encrypted(root, path):
    info = {"location": path}
    for node in root.iter():
        for key, value in [*node.items(), (node.tag, node.text)]:
            if _local(key) in ("EncryptionLock", "Checksum") and value:
                info[_local(key)] = value[:80]
    return info


def _st_string(node, path):
    source = node.text
    if not any(_local(k) == "type" and v.split(":")[-1] == "string" for k, v in node.items()):
        return None
    if source.lstrip().startswith("<"):
        try:
            inner = _xml(source)
        except ValueError:
            return None
        if _local(inner.tag) == "EncryptedFile":
            return _encrypted(inner, path + "/string/EncryptedFile[1]")
    elif re.search(r":=|\b(?:THEN\b|RETURN\s*;|\w+\s*\([^;()]*\)\s*;)", source, re.I):
        return {"location": path + "/string", "text": source}
    return None


def _xml_payload(root, kind):
    rows, issues, protected = [], [], []
    model = None
    # A member may contain several independent models. Never descend into a protected one.
    for node, path in _walk(root):
        tag = _local(node.tag)
        if tag == "EncryptedFile":
            protected.append(_encrypted(node, path))
        elif tag == "StructuredTextModel":
            model = path
            if (node.text or "").strip():
                part = _st_string(node, path)
                if part is None:
                    issues.append(f"{path} 无法确认 ST 字符串正文")
                elif "text" in part:
                    rows.append(part)
                else:
                    protected.append(part)
            if any(_local(child.tag) not in ("Text", "EncryptedFile") or (child.tail or "").strip()
                   for child in node):
                issues.append(f"{path} 无法确认 ST 正文结构")
        elif tag == "Text" and "/StructuredTextModel[" in path:
            if any(_local(child.tag) in ("EncryptedFile", "StructuredTextModel") for child in node.iter()):
                issues.append(f"{path} 含嵌套模型或受保护内容，跳过此节点")
            else:
                rows.append({"location": path, "text": "".join(node.itertext())})
    if any(row["text"].strip() for row in rows):
        issues.extend(f"{p['location']} 受保护，未读取正文" for p in protected)
        return "st", rows, issues
    if protected:
        return "encrypted", protected, issues
    if issues:
        return "unknown", [], issues
    if model:
        if kind.partition("/")[0] == "Variables":
            return "unknown", [], [f"{model} 空 ST 模型不能证明变量表为空"]
        return "empty", [], []
    if ("Variables" in kind.split("/") and _local(root.tag) == "Variables"
            and not len(root) and not (root.text or "").strip()):
        return "empty", [], []
    for node, path in _walk(root):
        row = {"location": path, "tag": _local(node.tag),
               "attributes": node.attrib, "text": node.text or ""}
        if node.tag != row["tag"]:
            row["qname"] = node.tag
        if (node.tail or "").strip():
            row["tail"] = node.tail
        rows.append(row)
    return "xml", rows, []


_SLWD_FIELD = re.compile(r"\b(?:D|GN|N|G|Com|EC|AT|IV|RO|Const|Ord|R|A|NTP)=", re.ASCII)
_SLWD_SUSPECT = re.compile(r"(?:\++\s*[DN]\b|D\s*=.*\tN=)", re.ASCII | re.I)


class DeclarationIssue(str):
    """Keep the parser's text warning interface, without parsing prose in the CLI."""
    def __new__(cls, location, reason, code="partial_parse"):
        warning = super().__new__(cls, f"{location} {reason}" if location else reason)
        warning.location = location
        warning.code = code
        return warning


def _slwd(text):
    lines = text.splitlines(keepends=True)
    rows, issues = [], []
    group = ""
    i = 0
    while i < len(lines):
        if len(rows) >= 100_000 or len(issues) >= 1_000:
            issues.append(DeclarationIssue(f"L{i + 1}", "起声明或异常数超限，未解析"))
            break
        line = lines[i].lstrip().rstrip("\r\n")
        i += 1
        if line.startswith("+GN="):
            group = line[4:].split("\t", 1)[0]
            continue
        if not line.startswith("++D="):
            if _SLWD_SUSPECT.match(line):
                issues.append(DeclarationIssue(f"L{i}", "疑似损坏的 SLWD 声明，未按有效声明读取",
                                               "malformed_declaration"))
            elif rows and line.startswith("+") and (
                    not re.match(r"\+[A-Za-z_]\w*=", line) or _SLWD_FIELD.match(line, 1)):
                # Bare '+' can occur in a table header, but after a declaration
                # it may be part of a value or comment. Never guess its owner.
                issues.append(DeclarationIssue(f"L{i}", "SLWD 加号续行归属不明", "malformed_declaration"))
            elif line.startswith("++") or (line and not line.startswith(("[SLWD", "/SLWD", "_", "+"))):
                issues.append(DeclarationIssue(f"L{i}", "无法识别的 SLWD 声明", "malformed_declaration"))
            continue
        start = i
        while i < len(lines):
            # A damaged D=... TAB N=... row must not donate fields to its neighbor.
            next_line = lines[i].lstrip()
            if next_line.startswith("+") or _SLWD_SUSPECT.match(next_line):
                break
            i += 1
        location = f"L{start}" if i == start else f"L{start}-{i}"
        dtype, *columns = line[4:].split("\t")
        row = {"D": dtype, "GN": group, "location": location,
               "raw": "".join(lines[start - 1:i]).removesuffix("\n").removesuffix("\r")}
        for j in range(start, i):
            # Only physical TABs can start a new column. The prefix may be comment text.
            prefix, *tail = lines[j].rstrip("\r\n").split("\t")
            if _SLWD_FIELD.search(prefix.replace("$t", " ")):
                issues.append(DeclarationIssue(f"L{j + 1}", "SLWD 续行疑似字段前缺少 TAB，仅保留原文"))
            for part in tail:
                if _SLWD_FIELD.match(part):
                    columns.append(part)
                elif part:
                    issues.append(DeclarationIssue(f"L{j + 1}", "SLWD 续行字段归属不明，仅保留原文"))
        for part in columns:
            key, sep, value = part.partition("=")
            if not sep or not key or key in row or key in ("group", "comment"):
                if part:
                    issues.append(DeclarationIssue(location, "SLWD 字段缺键或重复，见原文"))
            else:
                row[key] = value
        if not dtype.strip() or not row.get("N", "").strip():
            issues.append(DeclarationIssue(location, "缺少 D 或 N", "malformed_declaration"))
        elif any(_SLWD_FIELD.search(value.replace("$t", " ")) for value in (dtype, row["N"])):
            issues.append(DeclarationIssue(location, "疑似损坏的 SLWD 声明，类型或名称中疑似缺少 TAB",
                                           "malformed_declaration"))
        # A mixed I/O group may contain explicit directions different from GN.
        row["group"] = row.get("G") or group
        row["comment"] = row.get("Com", "").replace("$t", " ")
        if "EC" in row:
            # EC is opaque, possibly multiline. Retain its exact value up to
            # the next physical column, without interpreting XML or $ escapes.
            row["EC"] = row["raw"].partition("\tEC=")[2].partition("\t")[0]
        rows.append(row)
    return ("slwd" if rows or issues else "empty"), rows, issues


def _skip_bad(text, start):
    """Find a safe next boundary, never split on braces inside a quoted TXT."""
    opening = text[start]
    if opening not in "{[":
        pos = text.find("{", start + 1)
        return len(text) if pos < 0 else pos
    closing = "}" if opening == "{" else "]"
    depth = 0
    quoted = escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == opening:
            depth += 1
        elif ch == closing:
            depth -= 1
            if not depth:
                return i + 1
    return len(text)


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 键重复")
    return obj


_STRICT = json.JSONDecoder(object_pairs_hook=_object)
_RELAXED = json.JSONDecoder(strict=False, object_pairs_hook=_object)


def _read_doc(text, start):
    try:
        obj, end = _STRICT.raw_decode(text, start)
        return obj, end, ""
    except json.JSONDecodeError as exc:
        if exc.pos >= len(text) or text[exc.pos] not in "\r\n\t":
            raise
        # Some exports put literal line breaks in IST.TXT. Retain the strict error offset.
        obj, end = _RELAXED.raw_decode(text, start)
        return obj, end, f"字符 {exc.pos} 存在未转义的换行或 TAB，已兼容读取"


def _ladder(text, kind):
    rows, issues = [], []
    pos = number = 0
    while pos < len(text):
        if text[pos].isspace() or text[pos] == "\ufeff":
            pos += 1
            continue
        if number >= 50_000 or len(issues) >= 1_000:
            issues.append(f"段数或异常数超限，字符 {pos} 起未解析")
            break
        start = pos
        number += 1
        try:
            obj, pos, warning = _read_doc(text, start)
            # Reject non-finite numbers and lone surrogates before CLI serialization.
            json.dumps(obj, allow_nan=False, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError) as exc:
            pos = _skip_bad(text, start)
            issues.append(f"segment[{number}] chars[{start}:{pos}] JSON 未解析 {exc}")
            continue
        location = f"segment[{number}] chars[{start}:{pos}]"
        if warning:
            issues.append(f"{location} {warning}")
        if not isinstance(obj, dict) or not isinstance(obj.get("CLs"), list):
            issues.append(f"{location} 缺少 CLs 数组")
            continue
        for field in ("CLs", "VLs"):
            items = obj.get(field, [])
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                issues.append(f"{location} {field} 结构异常")
                break
        else:
            if any(not isinstance(c.get("__type"), str) for c in obj["CLs"]):
                issues.append(f"{location} CLs 元素缺少有效 __type")
            # Source keys are opaque, including names used by the query envelope.
            rows.append({"data": obj, "location": location, "segment": number})
    fmt = "ladder" if rows or "Ladder" in kind or '"CLs"' in text else "unknown"
    return fmt, rows, issues


def parse_payload(raw: bytes, kind: str, *, device=False, field=None) -> tuple[str, list[dict], list[str]]:
    """Identify by content first. Positions index decoded characters or original bytes."""
    offset = len(codecs.BOM_UTF8) if raw.startswith(codecs.BOM_UTF8) else 0
    if raw.startswith(NRBF_MAGIC, offset):
        from smc2_nrbf import parse_nrbf
        rows, issues = parse_nrbf(raw, field)
        return "nrbf", rows, issues
    try:
        text, encoding = _decode(raw)
        head = text.lstrip()
        if not head:
            return "empty", [], []
        if "\0" in text:
            raise ValueError("含 NUL 或缺少编码 BOM")
        if head.startswith("<"):
            root = _xml(text, encoding)
            redacted = _redact(root, device=device)
            fmt, rows, issues = _xml_payload(root, kind)
            if redacted:
                # Masking is not a parse failure: give it its own code so a
                # weak agent does not read it as "data could not be read".
                issues.append(DeclarationIssue(
                    "", "已遮蔽 XML 敏感字段值（结构完整，仅值不显示），"
                        "如需核对请在本地查看", "redacted"))
            return fmt, rows, issues
        if re.match(r"(?:\[SLWD(?:[ \t][^\]\r\n]*)?\]|/SLWD(?:[ \t][^\r\n]*)?)(?=\s|$)", head):
            result = _slwd(text)
            if result[0] == "empty" and kind.partition("/")[0] == "PouBody":
                return "unknown", [], ["空 SLWD 变量表不能证明程序体为空"]
            return result
        if head.startswith(("{", "[")) or "Ladder" in kind:
            return _ladder(text, kind)
    except ValueError as exc:
        return "unknown", [], [str(exc)]
    return "unknown", [], ["未识别的载荷格式"]


def draw_segment(segment: dict) -> str:
    """Bounded, sparse X/Y preview. Empty cells do not imply wiring."""
    cells = {}
    skipped = 0
    lines = ["X/Y  HL=--- VL=|  (coordinate preview only)"]
    for key in ("CLs", "VLs"):
        items = segment.get(key, [])
        skipped += max(0, len(items) - 80)
        for item in items[:80]:
            x, y = item.get("X"), item.get("Y")
            if not all(type(n) is int and abs(n) < 1_000_000 for n in (x, y)):
                skipped += 1
                continue
            typ = item.get("__type", "?")
            value = (item.get("Name") or item.get("Var")) if typ in ("FB", "F") else \
        (item.get("Var") or item.get("Name") or item.get("Label"))
            label = str(typ)[:8] + (":" + value[:12] if isinstance(value, str) else "")
            if typ == "LD" and item.get("Not") is True:
                label = "!" + label
            if typ == "HL":
                label = "---"
            previous = cells.get((x, y), "")
            cells[x, y] = "|" + previous if key == "VLs" else previous + label
    xs = sorted({x for x, y in cells})[:8]
    ys = sorted({y for x, y in cells})[:16]
    lines.append(" " * 9 + "".join(f"X{x:<15}" for x in xs))
    for y in ys:
        line = f"Y{y:<8}"
        for x in xs:
            label = "".join(c if c.isprintable() else "?" for c in cells.pop((x, y), ""))
            if len(label) > 15:
                label = label[:14] + "~"
            line += f"{label:<16}"
        lines.append(line.rstrip())
    if cells or skipped:
        lines.append(f"Omitted: {len(cells)} cells, {skipped} items (limits or missing X/Y)")
    if skipped:
        lines.extend(_topology_sketch(segment))
    return "\n".join(lines)


def _topology_label(item):
    typ = item.get("__type", "?") if isinstance(item, dict) else "?"
    if typ == "HL":
        return "---"
    if typ == "IST":
        text = item.get("TXT")
        return f"IST[{text.count(chr(10)) + bool(text)} lines]" if isinstance(text, str) else "IST"
    value = (item.get("Name") or item.get("Var")) if typ in ("FB", "F") else \
        (item.get("Var") or item.get("Name") or item.get("Label"))
    label = str(typ)[:8] + (":" + value[:24] if isinstance(value, str) else "")
    if typ == "LD" and item.get("Not") is True:
        label = "!" + label
    if typ in ("FB", "F"):
        pins = []
        for side in ("In", "Out"):
            args = [str(pin.get("Arg", ""))[:16] for pin in item.get(side, [])
                    if isinstance(pin, dict)][:6]
            if args:
                pins.append(side + "(" + ",".join(args) + ")")
        if pins:
            label += " " + " ".join(pins)
    return "".join(c if c.isprintable() else "?" for c in label)[:96]


def _topology_sketch(segment):
    """Text topology when coordinates are missing: rows by Y, order by X/index.

    Series/parallel structure only; wiring stays unverified and the raw
    segment remains the evidence. Bounded like the coordinate preview.
    """
    items = [item for item in segment.get("CLs", []) if isinstance(item, dict)][:80]
    if not items:
        return []
    def coord(item, key):
        value = item.get(key)
        return value if type(value) is int and abs(value) < 1_000_000 else 0
    rows = {}
    for index, item in enumerate(items):
        rows.setdefault(coord(item, "Y"), []).append((coord(item, "X"), index, item))
    lines = ["Topology sketch (missing coordinates; series order by X/index, rows by Y, wiring unverified):"]
    for y in sorted(rows)[:16]:
        chain = " -- ".join(_topology_label(item) for _, _, item in sorted(rows[y]))
        lines.append(f"| Y{y}: {chain} --|")
    joins = sorted({coord(v, "X") for v in segment.get("VLs", []) if isinstance(v, dict)})
    if joins:
        lines.append("Vertical joins (VLs) at X: " + ",".join(map(str, joins[:16]))
                     + " (parallel branches merge there, unverified)")
    comment = segment.get("CMT")
    if isinstance(comment, str) and comment.strip():
        text = "".join(c if c.isprintable() else "?" for c in comment.strip())[:80]
        lines.append("Comment: " + text)
    return lines
