"""Bounded MS-NRBF record reader. Types are labels, never imports or constructors."""

import codecs
import math
import re
import struct
from collections import deque
from uuid import UUID

from smc2_payload import NRBF_MAGIC, _sensitive, safe_xml


_FORMATS = {
    1: ("Boolean", "B"), 2: ("Byte", "B"), 6: ("Double", "d"), 7: ("Int16", "h"),
    8: ("Int32", "i"), 9: ("Int64", "q"), 10: ("SByte", "b"), 11: ("Single", "f"),
    12: ("TimeSpan", "q"), 13: ("DateTime", "Q"), 14: ("UInt16", "H"),
    15: ("UInt32", "I"), 16: ("UInt64", "Q"),
}
_TYPES = ("Primitive", "String", "Object", "SystemClass", "Class",
          "ObjectArray", "StringArray", "PrimitiveArray")
_ARRAYS = {15: 0, 16: 2, 17: 1}
_GUID_TYPES = ["Int32", "Int16", "Int16"] + ["Byte"] * 8
_PRIVATE = re.compile(r"encrypted|credential|private|(?:^|[/_.])(?:user|login|owner|account|path)$"
                      r"|serialnumber|ipaddress|hostname|macaddress|username|author|email", re.I)
_PERSONAL = re.compile(r"@|\\|(?:^|[\s:=])(?:[a-z]:)?/|(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", re.I)


def _location(start, end):
    return f"bytes[{start}:{end}]"


def _sensitive_name(name):
    return _sensitive(name, "", True) or _PRIVATE.search(name)


def _reachable(objects, seeds):
    """Follow each edge at most once, including forward, shared and cyclic references."""
    seen = set(seeds)
    pending = deque(seeds)
    while pending:
        for item in objects[pending.popleft()]["members"]:
            target = item.get("ref_id")
            if target is not None and target not in seen:
                seen.add(target)
                pending.append(target)
    return seen


class _Reader:
    def __init__(self, raw, start):
        self.raw = raw
        self.pos = start
        self.records = self.slots = 0
        self.schemas = {}
        self.libraries = set()
        self.objects = {}

    def take(self, size):
        if self.pos + size > len(self.raw):
            raise ValueError("记录截断")
        self.pos += size
        return self.raw[self.pos - size:self.pos]

    def byte(self):
        return self.take(1)[0]

    def integer(self):
        return int.from_bytes(self.take(4), "little", signed=True)

    def count(self, n):
        if n < 0 or self.slots + n > 32_000:
            raise ValueError("成员或数组元素数量无效或超限")
        self.slots += n
        return n

    def string(self, limit=65_536):
        size = 0
        for shift in range(0, 35, 7):
            octet = self.byte()
            size |= (octet & 127) << shift
            if octet < 128:
                if size > limit:
                    raise ValueError("字符串长度超限")
                try:
                    return self.take(size).decode("utf-8")
                except UnicodeError:
                    raise ValueError("字符串不是 UTF-8") from None
        raise ValueError("字符串长度编码无效")

    def name(self):
        name = self.string(512)
        # Generic class labels may carry a dotted assembly version, not an IP address.
        if not name or not name.isprintable() or _PERSONAL.search(re.sub(r"Version=[\d.]+", "", name)):
            raise ValueError("类名或成员名无效")
        return name

    def primitive(self, code):
        if code not in _FORMATS:
            raise ValueError("不支持的基元类型")
        _, fmt = _FORMATS[code]
        value, = struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))
        if code == 1:
            if value > 1:
                raise ValueError("布尔值无效")
            return bool(value)
        if not math.isfinite(value):
            raise ValueError("非有限数值")
        return value

    def library(self):
        if self.integer() not in self.libraries:
            raise ValueError("未声明的库 ID")

    def type_info(self, kind):
        if kind >= len(_TYPES):
            raise ValueError("不支持的成员类型")
        if kind in (0, 7):
            code = self.byte()
            if code not in _FORMATS:
                raise ValueError("不支持的基元类型")
            return code
        if kind in (3, 4):
            name = self.name()
            if kind == 4:
                self.library()
            return name

    def schema(self, tag, oid):
        if tag == 1:  # ClassWithId reuses metadata, never the original member values.
            source = self.integer()
            if source not in self.schemas:
                raise ValueError("未声明的类元数据 ID")
            schema = self.schemas[source]
            self.count(len(schema[1]))
            return schema
        name = self.name()
        n = self.count(self.integer())
        members = [self.name() for _ in range(n)]
        if len(set(members)) != n:
            raise ValueError("类成员重名")
        kinds = self.take(n)
        fields = [(key, kind, self.type_info(kind)) for key, kind in zip(members, kinds)]
        if tag == 5:
            self.library()
        self.schemas[oid] = name, fields, tag == 4
        return self.schemas[oid]

    def next_tag(self):
        while True:
            self.records += 1
            if self.records > 32_000:
                raise ValueError("记录数超限")
            tag = self.byte()
            if tag != 12:  # BinaryLibrary
                return tag
            lib = self.integer()
            if lib <= 0 or lib in self.libraries:
                raise ValueError("库 ID 无效或重复")
            self.libraries.add(lib)
            self.string(2048)

    def value(self, kind, info, depth, remaining=None):
        start = self.pos
        row = {"type": _TYPES[kind]}
        if kind == 0:
            row.update(type=_FORMATS[info][0], value=self.primitive(info))
        else:
            tag = self.next_tag()
            if tag == 10:
                row["value"] = None
            elif tag in (13, 14) and remaining is not None:
                count = self.byte() if tag == 13 else self.integer()
                if not 1 <= count <= remaining:
                    raise ValueError("数组空值数量无效")
                row.update(value=None, count=count)
            elif tag == 8 and kind == 2:
                code = self.byte()
                value = self.primitive(code)
                row.update(type=_FORMATS[code][0], value=value)
            else:
                row["ref_id"] = self.integer() if tag == 9 else self.object(tag, depth + 1)
                if kind == 7:
                    row["element_type"] = _FORMATS[info][0]
                elif kind in (3, 4):
                    row["declared_class"] = info
        row["location"] = _location(start, self.pos)
        return row

    def array(self, tag, obj, depth):
        if tag == 7:  # BinaryArray, single zero-based dimension
            if self.byte() != 0 or self.integer() != 1:
                raise ValueError("仅支持一维零基数组")
        n = self.count(self.integer())
        kind = self.byte() if tag == 7 else _ARRAYS[tag]
        info = self.type_info(kind)
        dtype = _FORMATS[info][0] if kind == 0 else _TYPES[kind]
        obj.update(kind="array", element_type=dtype, length=n)
        index = 0
        while index < n:
            item = self.value(kind, info, depth, n - index)
            obj["members"].append(dict(item, index=index))
            index += item.get("count", 1)

    def object(self, tag, depth):
        if depth > 32 or len(self.objects) >= 12_000:
            raise ValueError("嵌套深度或对象数超限")
        if tag not in (1, 4, 5, 6, 7, 15, 16, 17):
            raise ValueError(f"不支持的记录类型 {tag}")
        start = self.pos - 1
        oid = self.integer()
        if not oid or oid in self.objects:
            raise ValueError("对象 ID 无效或重复")
        obj = self.objects[oid] = {"object_id": oid, "members": []}
        if tag == 6:
            obj.update(kind="string", value=self.string())
        elif tag in (1, 4, 5):
            name, fields, system = self.schema(tag, oid)
            obj.update(kind="class", class_name=name)
            for field, kind, info in fields:
                obj["members"].append(dict(self.value(kind, info, depth), field=field))
            if system and name == "System.Guid":
                members = obj["members"]
                if ([m["field"] for m in members] == ["_" + c for c in "abcdefghijk"]
                        and [m["type"] for m in members] == _GUID_TYPES):
                    data = struct.pack("<ihh8B", *(m["value"] for m in members))
                    obj["value"] = str(UUID(bytes_le=data))
        else:
            self.array(tag, obj, depth)
        obj["location"] = _location(start, self.pos)
        return oid

    def read(self):
        if len(self.raw) > 8 * 1024**2:
            raise ValueError("成员长度超限")
        if self.byte() != 0 or self.integer() != 1 or self.integer() != -1:
            raise ValueError("不支持的流头")
        if self.integer() != 1 or self.integer() != 0:
            raise ValueError("版本号不符")
        while (tag := self.next_tag()) != 11:  # MessageEnd
            self.object(tag, 0)
        if 1 not in self.objects:
            raise ValueError("缺少根对象")
        for obj in self.objects.values():
            for item in obj["members"]:
                if "ref_id" not in item:
                    continue
                target = self.objects.get(item["ref_id"])
                if target is None:
                    raise ValueError("缺失引用目标")
                kind = item["type"]
                if ((kind == "String" and target["kind"] != "string")
                        or (kind in ("Class", "SystemClass") and target["kind"] != "class")
                        or (kind.endswith("Array") and target["kind"] != "array")
                        or (kind == "PrimitiveArray" and target["element_type"] != item["element_type"])
                        or (kind == "StringArray" and target["element_type"] != "String")):
                    raise ValueError("引用类型不符")
        if len(_reachable(self.objects, {1})) != len(self.objects):
            raise ValueError("存在从根对象不可达的记录")


def _private_objects(objects):
    hidden = set()
    for oid, obj in objects.items():
        if _sensitive_name(obj.get("class_name", "")):
            hidden.add(oid)
        if obj["kind"] == "string":
            value = obj["value"]
            if (len(value) > 4096 or not value.isprintable() or "<" in value
                    or _sensitive_name(value) or _PERSONAL.search(value)):
                hidden.add(oid)
        for item in obj["members"]:
            if "ref_id" not in item:
                continue
            key, ref = item.get("field", ""), item["ref_id"]
            if _sensitive_name(key) or _sensitive_name(item.get("declared_class", "")):
                hidden.add(ref)
            if key.strip("_").casefold() in ("name", "key"):
                value = objects[ref].get("value")
                if isinstance(value, str) and (len(value) > 512 or _sensitive_name(value)):
                    hidden.add(oid)
    return _reachable(objects, hidden)


def _rows(objects, field, issues):
    hidden = _private_objects(objects) if field else set()
    redacted = False
    budget = 2 * 1024**2
    for oid, obj in objects.items():
        if obj["kind"] == "string" and oid != 1:
            continue
        if not field or field in obj.get("class_name", "").casefold():
            yield {key: value for key, value in obj.items() if key not in ("members", "value")}
        for item in obj["members"]:
            key = item.get("field", "")
            if field and field not in key.casefold():
                continue
            row = {k: v for k, v in item.items() if k != "value"}
            row["object_id"] = oid
            target = objects[item["ref_id"]] if "ref_id" in item else item
            if field and ("value" in target or target.get("kind") == "array"):
                if (oid in hidden or item.get("ref_id") in hidden or _sensitive_name(key)
                        or _sensitive(key, str(target.get("value")), True)):
                    redacted = row["redacted"] = True
                elif target.get("kind") == "array":
                    # Do not expand opaque byte buffers, strings or nested object graphs.
                    row.update(length=target["length"], element_type=target["element_type"],
                               value_location=target["location"])
                    if (target["length"] <= 256
                            and target["element_type"] in ("Boolean", "Int16", "UInt16", "UInt32",
                                                           "Int32", "UInt64", "Int64", "Single", "Double")):
                        row["value"] = [i["value"] for i in target["members"]]
                    else:
                        redacted = row["redacted"] = True
                else:
                    row["value"] = target["value"]
                    if "ref_id" in item:
                        row["value_location"] = target["location"]
                if "value" in row:
                    budget -= len(str(row["value"]).encode("utf-8"))
                    if budget < 0:
                        issues.append("NRBF 字段输出超限，请缩小字段范围")
                        return
            yield row
    if redacted:
        issues.append("NRBF 已隐藏敏感、过长或非纯文本字段值")


def _ecat_tail(raw, start, field, header, issues):
    """Read only the two observed, contiguous EtherCAT XML envelopes after MessageEnd."""
    layouts = (("EcatProjectEsiData", {"ID", "Modified"}, {"EsiSources": set(), "Slaves": set()}),
               ("EcatModelSourceExtData", set(), {"PartInformation": {"Name", "Size"}}))
    lengths = []
    for tag, attrs, children in layouts:
        if not raw.startswith(codecs.BOM_UTF8 + b"<?xml", start):
            break
        closing = f"</{tag}>".encode()
        last = raw.find(closing, start, start + 65536)
        if last < 0:
            break
        end = last + len(closing)
        try:
            root = safe_xml(raw[start:end])
        except ValueError:
            break
        if (root.tag != tag or root.attrib.keys() != attrs or [n.tag for n in root] != list(children)
                or any(len(n) or n.attrib.keys() != children[n.tag] for n in root)
                or any((n.text or "").strip() or (n.tail or "").strip() for n in root.iter())):
            break
        if lengths and root[0].get("Size") != str(lengths[0]):
            break
        lengths.append(end - start)
        location = _location(start, end)
        header.setdefault("xml_sections", []).append({"tag": tag, "location": location})
        for node in root.iter():
            path = "/" + tag + ("" if node is root else "/" + node.tag)
            row = {"kind": "xml", "tag": node.tag, "location": location + path,
                   "attribute_names": list(node.attrib)}
            if field:
                selected = {k: v for k, v in node.items() if field in k.casefold()}
                if not selected and field not in node.tag.casefold():
                    continue
                for key, value in selected.items():
                    if (len(value) > 128 or not value.isprintable() or _PERSONAL.search(value)
                            or _sensitive_name(value) or "<" in value):
                        row["redacted"] = True
                        issues.append("已隐藏附加 XML 的敏感或异常属性值")
                    else:
                        row.setdefault("attributes", {})[key] = value
            yield row
        start = end
    # "Mdel" is the literal spelling on disk. The two sizes refer to different
    # UTF-8 documents, in bytes including each BOM, not decoded character counts.
    if lengths:
        marker = "@@@EcatMdelSourceFileInfo@@@".encode("utf-16le")
        stop = start + 4 + len(marker)
        if (len(lengths) == 2 and raw.startswith(marker, start + 4)
                and int.from_bytes(raw[start:start + 4], "little") == lengths[1]):
            header["ecat_footer"] = {"location": _location(start, stop), "xml_bytes": lengths}
            start = stop
        else:
            issues.append("EtherCAT 附加 XML 或尾标不完整，长度未核实")
    header["unparsed_bytes"] = len(raw) - start
    if start < len(raw):
        issues.append(f"NRBF 流后 {_location(start, len(raw))} 未解析")


def parse_nrbf(raw: bytes, field=None):
    """Return evidence and issues. A signature alone is not a parsed object stream."""
    offset = len(codecs.BOM_UTF8) if raw.startswith(codecs.BOM_UTF8) else 0
    if not raw.startswith(NRBF_MAGIC, offset):
        return [], ["NRBF 头部签名不符"]
    header = {"location": _location(offset, offset + len(NRBF_MAGIC)),
              "signature": NRBF_MAGIC.hex().upper()}
    reader = _Reader(raw, offset)
    try:
        reader.read()
    except ValueError as exc:
        return [header], [f"NRBF 记录未完整解析，未反序列化：{exc}，字节偏移 {reader.pos}"]
    issues = []
    header.update(root_id=1, object_count=len(reader.objects), stream_end=reader.pos,
                  tail_bytes=len(raw) - reader.pos)
    field = (field or "").casefold()
    rows = [header, *_rows(reader.objects, field, issues)]
    rows.extend(_ecat_tail(raw, reader.pos, field, header, issues))
    return rows, issues
