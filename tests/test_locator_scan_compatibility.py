"""Keep locator scan compatibility and the NRBF reader's original record budget."""

import ast
import hashlib
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/plc-omron-code-locator"
sys.path.insert(0, str(SKILL / "scripts"))

from smc2_nrbf import _Reader


def library(library_id):
    return b"\x0c" + struct.pack("<i", library_id) + b"\x07Library"


class LocatorManifest(unittest.TestCase):
    def test_manifest_declares_mit_and_preserves_license_text(self):
        header = (SKILL / "SKILL.md").read_text(encoding="utf-8").splitlines()[:5]
        self.assertEqual(header[:2], ["---", "name: plc-omron-code-locator"])
        self.assertTrue(header[2].startswith("description: "))
        self.assertEqual(header[3:], ["license: MIT", "---"])
        license_text = (SKILL / "LICENSE").read_bytes()
        self.assertTrue(license_text.startswith(b"MIT License\n"))
        self.assertEqual(hashlib.sha256(license_text).hexdigest(),
                         "d5dc0ef22be8c51e3b37d4e1cfa659a033011d78d38dac9bdcfbf2eec909d47e")

    def test_runtime_has_no_unconditional_truthy_loops(self):
        unconditional = []
        for path in sorted((SKILL / "scripts").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.While):
                    try:
                        value = ast.literal_eval(node.test)
                    except (ValueError, TypeError):
                        continue
                    if value:
                        unconditional.append((path.relative_to(SKILL).as_posix(), node.lineno))
        self.assertEqual(unconditional, [])


class NextTagBudget(unittest.TestCase):
    def test_returns_tag_after_zero_one_or_multiple_libraries(self):
        for ids in ((), (1,), (1, 2, 3), (2_147_483_647,)):
            for tag in (0, 6, 10, 11, 255):
                with self.subTest(ids=ids, tag=tag):
                    prefix = b"prefix" + b"".join(library(value) for value in ids)
                    reader = _Reader(prefix + bytes([tag]) + b"unread", 6)
                    self.assertEqual(reader.next_tag(), tag)
                    self.assertEqual(reader.pos, len(prefix) + 1)
                    self.assertEqual(reader.records, len(ids) + 1)
                    self.assertEqual(reader.libraries, set(ids))

    def test_invalid_or_duplicate_library_id_preserves_cursor_and_error(self):
        for prefix in (b"", library(1)):
            for library_id in (0, -1, -2_147_483_648, 1):
                if not prefix and library_id == 1:
                    continue
                with self.subTest(prefix=bool(prefix), library_id=library_id):
                    reader = _Reader(prefix + library(library_id) + b"\x0b", 0)
                    with self.assertRaises(ValueError) as raised:
                        reader.next_tag()
                    self.assertIs(type(raised.exception), ValueError)
                    self.assertEqual(str(raised.exception), "库 ID 无效或重复")
                    self.assertEqual(reader.pos, len(prefix) + 5)
                    self.assertEqual(reader.records, 2 if prefix else 1)
                    self.assertEqual(reader.libraries, {1} if prefix else set())

    def test_empty_or_truncated_library_preserves_partial_state(self):
        head = b"\x0c" + struct.pack("<i", 1)
        for raw, position, records, libraries in (
                (b"", 0, 1, set()),
                (b"\x0c", 1, 1, set()),
                (head[:-1], 1, 1, set()),
                (head, 5, 1, {1}),
                (head + b"\x05abc", 6, 1, {1}),
                (head + b"\x80", 6, 1, {1}),
                (library(1), len(library(1)), 2, {1})):
            with self.subTest(raw=raw):
                reader = _Reader(raw, 0)
                with self.assertRaises(ValueError) as raised:
                    reader.next_tag()
                self.assertIs(type(raised.exception), ValueError)
                self.assertEqual(str(raised.exception), "记录截断")
                self.assertEqual((reader.pos, reader.records), (position, records))
                self.assertEqual(reader.libraries, libraries)

    def test_last_record_is_allowed(self):
        reader = _Reader(b"prefix\x0bunread", 6)
        reader.records = 31_999
        self.assertEqual(reader.next_tag(), 11)
        self.assertEqual((reader.pos, reader.records), (7, 32_000))

    def test_exhausted_budget_fails_before_reading_and_keeps_increment(self):
        for raw in (b"prefix", b"prefix\x0b", b"prefix" + library(1)):
            for records in (32_000, 32_001):
                with self.subTest(raw=raw, records=records):
                    reader = _Reader(raw, 6)
                    reader.records = records
                    with patch.object(reader, "take", wraps=reader.take) as take:
                        with self.assertRaises(ValueError) as raised:
                            reader.next_tag()
                        take.assert_not_called()
                    self.assertIs(type(raised.exception), ValueError)
                    self.assertEqual(str(raised.exception), "记录数超限")
                    self.assertEqual((reader.pos, reader.records), (6, records + 1))
                    self.assertEqual(reader.libraries, set())

    def test_full_legal_library_chain_retains_all_32000_records(self):
        raw = b"".join(library(value) for value in range(1, 32_000)) + b"\x0b"
        reader = _Reader(raw, 0)
        self.assertEqual(reader.next_tag(), 11)
        self.assertEqual((reader.pos, reader.records), (len(raw), 32_000))
        self.assertEqual(reader.libraries, set(range(1, 32_000)))

    def test_library_chain_exhaustion_keeps_terminal_tag_unread(self):
        for initial, count in ((31_999, 1), (31_998, 2), (0, 32_000)):
            with self.subTest(initial=initial, count=count):
                chain = b"".join(library(value) for value in range(1, count + 1))
                reader = _Reader(chain + b"\x0b", 0)
                reader.records = initial
                with self.assertRaises(ValueError) as raised:
                    reader.next_tag()
                self.assertIs(type(raised.exception), ValueError)
                self.assertEqual(str(raised.exception), "记录数超限")
                self.assertEqual((reader.pos, reader.records), (len(chain), 32_001))
                self.assertEqual(reader.libraries, set(range(1, count + 1)))

    def test_nested_values_share_total_budget(self):
        arrays = b"\x10" + struct.pack("<ii", 1, 1) + b"\x10" + struct.pack("<ii", 2, 1)
        prefix = arrays + library(1)
        raw = prefix + b"\x0a\x0b"
        reader = _Reader(raw, 0)
        reader.records = 31_996
        self.assertEqual(reader.value(2, None, 0),
                         {"type": "Object", "ref_id": 1, "location": f"bytes[0:{len(raw) - 1}]"})
        self.assertEqual((reader.pos, reader.records), (len(raw) - 1, 32_000))
        self.assertEqual(reader.libraries, {1})
        self.assertIsNone(reader.objects[2]["members"][0]["value"])
        with self.assertRaisesRegex(ValueError, "^记录数超限$"):
            reader.next_tag()
        self.assertEqual((reader.pos, reader.records), (len(raw) - 1, 32_001))

        reader = _Reader(raw, 0)
        reader.records = 31_997
        with self.assertRaises(ValueError) as raised:
            reader.value(2, None, 0)
        self.assertIs(type(raised.exception), ValueError)
        self.assertEqual(str(raised.exception), "记录数超限")
        self.assertEqual((reader.pos, reader.records), (len(prefix), 32_001))
        self.assertEqual(reader.libraries, {1})
        self.assertEqual(set(reader.objects), {1, 2})
        self.assertEqual(reader.slots, 2)
