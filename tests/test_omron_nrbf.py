"""Small MS-NRBF data fixtures. These tests do not load any external types."""

import codecs
import json
from pathlib import Path
import re
import struct
import sys
import unittest
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "plc-omron-code-locator" / "scripts"))

from smc2_nrbf import parse_nrbf


def i32(value):
    return struct.pack("<i", value)


def text(value):
    raw = value.encode("utf-8")
    return bytes([len(raw)]) + raw


def string(oid, value):
    return b"\x06" + i32(oid) + text(value)


def ref(oid):
    return b"\x09" + i32(oid)


def cls(oid, fields, types, data, name="Unit", library=None):
    record = (b"\x04" if library is None else b"\x05") + i32(oid) + text(name)
    record += i32(len(fields)) + b"".join(text(key) for key in fields) + types
    return record + (b"" if library is None else i32(library)) + data


START = b"\0" + i32(1) + i32(-1) + i32(1) + i32(0)
END = b"\x0b"
LIBRARY = b"\x0c" + i32(2) + text("Sample.Assembly")


def region(raw, label):
    match = re.fullmatch(r"bytes\[(\d+):(\d+)\]", label)
    return raw[int(match[1]):int(match[2])]


class Records(unittest.TestCase):
    def test_ecat_contiguous_xml_parts_length_footer_and_unknown_tail(self):
        stream = START + cls(1, [], b"", b"") + END
        decl = codecs.BOM_UTF8 + b'<?xml version="1.0"?>'
        first = decl + b'<EcatProjectEsiData ID="A" Modified="0"><EsiSources/><Slaves/></EcatProjectEsiData>'
        second = decl + (f'<EcatModelSourceExtData><PartInformation Name="A" Size="{len(first)}"/>'
                         '</EcatModelSourceExtData>').encode()
        footer = i32(len(second)) + "@@@EcatMdelSourceFileInfo@@@".encode("utf-16le")
        raw = stream + first + second + footer
        rows, issues = parse_nrbf(raw, "Size")
        self.assertFalse(issues)
        self.assertEqual(rows[0]["unparsed_bytes"], 0)
        self.assertEqual(rows[0]["ecat_footer"]["xml_bytes"], [len(first), len(second)])
        self.assertEqual(rows[1]["attributes"], {"Size": str(len(first))})
        self.assertNotIn("attributes", str(parse_nrbf(raw)[0]))
        for sample in (raw[:-1], raw + b"extra", stream + first,
                       stream + first + second + i32(0) + footer[4:],
                       stream + first + second.replace(str(len(first)).encode(), b"0") + footer,
                       stream + b"gap" + first + second + footer,
                       raw.replace(b"<Slaves/>", b"<Slaves>HIDDEN</Slaves>"),
                       raw.replace(b"<Slaves/>", b"<EncryptedFile>HIDDEN</EncryptedFile>")):
            rows, issues = parse_nrbf(sample, "Slaves")
            self.assertTrue(issues)
            self.assertNotIn("HIDDEN", str((rows, issues)))
            self.assertIn("stream_end", rows[0])

    def test_structure_only_by_default_and_original_offsets_with_bom(self):
        fields = ["Rate", "RateLabel", "Ready", "Extra"]
        data = i32(-17) + ref(3) + b"\x01\x0a"
        obj = cls(1, fields, bytes([0, 1, 0, 2, 8, 1]), data, library=2)
        name = string(3, "模块")
        for prefix in (b"", codecs.BOM_UTF8):
            raw = prefix + START + LIBRARY + obj + name + END
            rows, issues = parse_nrbf(raw)
            self.assertFalse(issues)
            self.assertEqual((rows[0]["root_id"], rows[0]["object_count"]), (1, 2))
            self.assertEqual(rows[0]["stream_end"], len(raw))
            self.assertEqual(region(raw, rows[1]["location"]), obj)
            self.assertEqual([r["field"] for r in rows[2:]], fields)
            self.assertFalse(any("value" in r for r in rows))
            self.assertNotIn("模块", str(rows))
            self.assertNotIn("Sample.Assembly", str(rows))
            (_, rate, label), issues = parse_nrbf(raw, field="rATE")
            self.assertFalse(issues)
            self.assertEqual((rate["value"], label["value"]), (-17, "模块"))
            self.assertEqual(region(raw, rate["location"]), i32(-17))
            self.assertEqual(region(raw, label["location"]), ref(3))
            self.assertEqual(region(raw, label["value_location"]), name)
            self.assertIs(parse_nrbf(raw, "Ready")[0][-1]["value"], True)
            self.assertIsNone(parse_nrbf(raw, "Extra")[0][-1]["value"])

    def test_class_metadata_reuse_not_value_reuse_and_array_null_run(self):
        root = b"\x10" + i32(1) + i32(6)
        first = cls(2, ["MajorVersion"], b"\x00\x08", i32(3))
        second = b"\x01" + i32(3) + i32(2) + i32(5)
        nulls = b"\x0d\x03"
        last = b"\x08\x0e\xff\xff"
        raw = START + root + first + second + nulls + last + END
        rows, issues = parse_nrbf(raw)
        self.assertFalse(issues)
        self.assertEqual(rows[1]["length"], 6)
        items = [r for r in rows if "index" in r]
        self.assertEqual([r["index"] for r in items], [0, 1, 2, 5])
        self.assertEqual(items[2]["count"], 3)
        self.assertEqual(region(raw, items[2]["location"]), nulls)
        self.assertEqual(items[-1]["type"], "UInt16")
        rows, issues = parse_nrbf(raw, "version")
        self.assertFalse(issues)
        self.assertEqual([(r["object_id"], r["value"]) for r in rows[1:]], [(2, 3), (3, 5)])

    def test_typed_guid_requires_the_actual_layout(self):
        guid = UUID("10203040-5060-7080-90a0-b0c0d0e0f000")
        keys = ["_" + c for c in "abcdefghijk"]
        types = bytes([0] * 11 + [8, 7, 7] + [2] * 8)
        for layout in (keys, list(reversed(keys))):
            data = cls(-3, layout, types, guid.bytes_le, name="System.Guid")
            raw = START + cls(1, ["NetworkId"], b"\x03" + text("System.Guid"), data) + END
            rows, issues = parse_nrbf(raw, "NetworkId")
            self.assertFalse(issues)
            self.assertEqual(rows[1]["ref_id"], -3)
            self.assertEqual(rows[1].get("value"), str(guid) if layout == keys else None)

    def test_primitive_array_layout_and_member_tail_are_not_assumed(self):
        items = struct.pack("<HH", 13, 17)
        for header in (b"\x0f" + i32(2) + i32(2), b"\x07" + i32(2) + b"\x00" + i32(1) + i32(2) + b"\x00"):
            data = header + b"\x0e" + items
            raw = START + cls(1, ["Ports"], b"\x07\x0e", ref(2)) + data + END
            rows, issues = parse_nrbf(raw + b"tail")
            self.assertEqual(rows[0]["tail_bytes"], 4)
            self.assertEqual(rows[0]["stream_end"], len(raw))
            self.assertIn(f"bytes[{len(raw)}:{len(raw) + 4}]", issues[0])
            self.assertEqual(rows[2]["element_type"], "UInt16")
            self.assertEqual(rows[3]["element_type"], "UInt16")
            self.assertEqual([region(raw, r["location"]) for r in rows[4:]], [items[:2], items[2:]])
            self.assertNotIn("tail", issues[0])
            (_, ports), issues = parse_nrbf(raw, "ports")
            self.assertFalse(issues)
            self.assertEqual(ports["value"], [13, 17])
            self.assertEqual(region(raw, ports["value_location"]), data)

    def test_opaque_byte_array_key_value_pair_and_private_text_are_hidden(self):
        raw = START + cls(1, ["Blob"], b"\x07\x02", b"\x0f" + i32(2) + i32(3) + b"\x02abc") + END
        rows, issues = parse_nrbf(raw, "Blob")
        self.assertTrue(issues)
        self.assertTrue(rows[-1]["redacted"])
        self.assertEqual(rows[-1]["length"], 3)
        for key, value in (("AuthToken", "HIDDEN"), ("Label", r"Q:\sample\HIDDEN"),
                           ("Label", "<Private>HIDDEN</Private>"), ("Label", "HIDDEN@example.org")):
            raw = START + cls(1, ["Key", "Value"], b"\x01\x01", string(2, key) + string(3, value)) + END
            rows, issues = parse_nrbf(raw, "Value")
            self.assertTrue(issues)
            self.assertTrue(rows[-1]["redacted"])
            self.assertNotIn("HIDDEN", str((rows, issues)))
            self.assertNotIn("value", rows[-1])

    def test_sensitive_field_cannot_be_read_through_alias_or_cycle(self):
        owner = cls(1, ["AuthToken", "Label", "Extra"], b"\x02\x01\x02", ref(2) + ref(3) + ref(2))
        nested = cls(2, ["Local", "Label", "Self"], b"\x00\x01\x02\x08", i32(921) + ref(3) + ref(2))
        raw = START + owner + nested + string(3, "HIDDEN") + END
        for key in ("Local", "Label"):
            rows, issues = parse_nrbf(raw, key)
            self.assertTrue(issues)
            self.assertTrue(all(r.get("redacted") for r in rows[1:]))
            self.assertNotIn("HIDDEN", str((rows, issues)))
            self.assertFalse(any("value" in r for r in rows))

    def test_no_partial_values_when_read_fails(self):
        raw = START + cls(1, ["Label"], b"\x01", string(2, "HIDDEN")) + END
        for n in range(9, len(raw)):
            rows, issues = parse_nrbf(raw[:n], "Label")
            self.assertTrue(issues)
            self.assertEqual(len(rows), 1)
            self.assertEqual(set(rows[0]), {"location", "signature"})
            self.assertNotIn("HIDDEN", json.dumps([rows, issues]))

    def test_invalid_or_unsupported_stops_with_header_only(self):
        malformed = [
            b"\x15", b"\x02", b"\x06" + i32(1) + b"\xff" * 5, b"\x06" + i32(1) + b"\x01\xff",
            b"\x06" + i32(1) + b"\xff\xff\x7f", b"\x01" + i32(1) + i32(2),
            b"\x0f" + i32(1) + i32(999_999), b"\x10" + i32(1) + i32(2) + b"\x0e" + i32(3),
            b"\x07" + i32(1) + b"\x00" + i32(2),
            b"".join(b"\x10" + i32(i + 1) + i32(1) for i in range(34)) + b"\x0a",
            cls(2, [], b"", b""), cls(1, [], b"", b"", library=2),
            cls(1, ["X", "X"], b"\x01\x01", b"\x0a\x0a"),
            cls(1, ["X"], b"\x01", ref(2)), cls(1, ["X"], b"\x01", ref(1)),
            cls(1, ["X"], b"\x00\x01", b"\x02"),
            cls(1, ["X"], b"\x00\x06", struct.pack("<d", float("nan"))),
            string(1, "HIDDEN") * 2, LIBRARY + LIBRARY, bytes(8 * 1024**2),
            cls(1, [], b"", b"") + string(2, "HIDDEN"),
        ]
        for i, data in enumerate(malformed):
            with self.subTest(i=i):
                rows, issues = parse_nrbf(START + data + END, "X")
                self.assertEqual(len(rows), 1)
                self.assertNotIn("root_id", rows[0])
                self.assertIn("未反序列化", issues[0])
                self.assertNotIn("HIDDEN", str((rows, issues)))
