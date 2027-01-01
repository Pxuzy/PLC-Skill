"""Synthetic SMC2 containers. Run with python -B -m unittest discover -s tests."""

import os
import stat
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/plc-omron-code-locator/scripts"))

import smc2_index
from smc2_index import Project


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "unpacked"
        self.folder.mkdir()
        self.archive = Path(temp.name) / "project.smc2"

    def pack(self, files):
        with ZipFile(self.archive, "w", compression=ZIP_DEFLATED) as archive:
            for name, raw in files.items():
                archive.writestr(name, raw)
        return self.archive

    def test_zip_and_unpacked_tree_use_one_lazy_index(self):
        raw = """<root xmlns:m="urn:omron">
          <m:Entity name="生产线" id="{A}" type="Solution">
            <ChildEntities><Entity type="Group"><ChildEntities>
              <m:Entity id="dup" name="A&amp;B" DN="段" m:extra="1"/>
              <Entity name="A&amp;B" id="dup"><Members/></Entity>
            </ChildEntities></Entity><Entity m:DN="任务"/></ChildEntities>
          </m:Entity><Entity name="另一设备"/>
        </root>""".encode("utf-16")
        files = {"unused": b"x", "d/p.OEM": raw, "d/item": b"value", "x/item": b""}
        for name, data in files.items():
            path = self.folder / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        for source in (self.pack(files), self.folder):
            with self.subTest(source=source), Project(source) as project:
                self.assertEqual(project.members, {k: len(v) for k, v in files.items()})
                self.assertEqual(project.read_bytes, {})
                project.load_oem()
                self.assertEqual(project.oem, "d/p.OEM")
                self.assertEqual(project.read_bytes, {"d/p.OEM": len(raw)})
                self.assertEqual([e["parent"] for e in project.entities], [None, 0, 1, 1, 0, None])
                self.assertEqual([e["id"] for e in project.entities], ["{A}", "", "dup", "dup", "", ""])
                self.assertEqual(project.entities[2]["attrs"]["{urn:omron}extra"], "1")
                self.assertEqual(project.entities[3]["path"], "/生产线/Group/A&B")
                self.assertEqual(project.nodes[3][0].tag, "Members")
                self.assertEqual(project.entities[4]["path"], "/生产线/任务")
                project.load_oem()
                self.assertEqual(project.read("d/item"), b"value")
                self.assertIs(project.read("d/item"), project.read("d/item"))
                self.assertEqual(project.read_bytes, {"d/p.OEM": len(raw), "d/item": 5})
                with self.assertRaises(ValueError):
                    project.read("../unused")

    def test_explicit_oem_or_unavailable_index(self):
        files = {"1/a.oem": b'<Entity id="a"/>', "2/a.oem": b"<Entity/>", "p.xml": b""}
        with Project(self.pack(files)) as project:
            for preferred in (None, "a.oem", "p.xml"):
                with self.assertRaises(ValueError):
                    project.load_oem(preferred)
            self.assertEqual(project.read_bytes, {})
            project.load_oem("1/a.oem")
            self.assertEqual(project.entities[0]["id"], "a")
        with Project(self.pack({"data": b""})) as project:
            with self.assertRaises(ValueError):
                project.load_oem()
            self.assertEqual(project.read("data"), b"")

    def test_bad_oem_does_not_supply_an_index(self):
        for raw in (b"<root/>", b"<Entity>", b"<!DOCTYPE root><Entity/>",
                    b'<Entity xmlns:a="urn:a" xmlns:b="urn:b" a:id="1" b:id="2"/>',
                    ("<r>" * 128 + "<Entity/>" + "</r>" * 128).encode("utf-16")):
            with self.subTest(raw=raw), Project(self.pack({"a.oem": raw})) as project:
                with self.assertRaises(ValueError):
                    project.load_oem()
                self.assertEqual(project.entities, [])

    def test_unsafe_archive_and_duplicate_names(self):
        link = ZipInfo("link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        backslash = ZipInfo(r"p\x")
        backslash.filename = backslash.orig_filename  # Windows rewrites names when creating ZIPs.
        for name in ("../x", "p/../", "c:x", "/path", "p//x", "p/./x", backslash, "file:ads", "A", "a/child", link):
            with self.subTest(name=name), self.assertRaises(ValueError):
                with Project(self.pack({"a": b"", name: b""})):
                    self.fail("unsafe project accepted")

    def test_bad_archive_and_bad_payload(self):
        self.archive.write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            with Project(self.archive):
                self.fail("invalid archive accepted")
        with ZipFile(self.archive, "w") as archive:
            archive.writestr("entry", b"payload")
        self.archive.write_bytes(self.archive.read_bytes().replace(b"payload", b"corrupt"))
        with Project(self.archive) as project:
            self.assertEqual(project.members, {"entry": 7})
            with self.assertRaises(ValueError):
                project.read("entry")

    def test_encrypted_entry_is_listable_only(self):
        self.pack({"protected.xml": b"content"})
        raw = bytearray(self.archive.read_bytes())
        raw[raw.index(b"PK\x03\x04") + 6] |= 1
        raw[raw.index(b"PK\x01\x02") + 8] |= 1
        self.archive.write_bytes(raw)
        with Project(self.archive) as project:
            self.assertEqual(project.members, {"protected.xml": 7})
            with self.assertRaisesRegex(ValueError, "encrypted"):
                project.read("protected.xml")
            self.assertEqual(project.read_bytes, {})

    def test_hard_link_and_file_change(self):
        item = self.folder / "one"
        item.write_bytes(b"a")
        with Project(self.folder) as project:
            item.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                project.read("one")
        os.link(item, self.folder / "two")
        with self.assertRaises(ValueError):
            with Project(self.folder):
                self.fail("hard link accepted")

    def test_limits_apply_before_processing(self):
        self.pack({"a.oem": b"<Entity/>", "b": b"123"})
        for key in ("MAX_ENTRIES", "MAX_MEMBER_BYTES", "MAX_TOTAL_BYTES"):
            with self.subTest(key=key), patch.object(smc2_index, key, 1), self.assertRaises(ValueError):
                with Project(self.archive):
                    self.fail("over-budget archive accepted")
        with Project(self.archive) as project:
            with patch.object(smc2_index, "MAX_OEM_BYTES", 1), self.assertRaises(ValueError):
                project.load_oem()
            with patch.object(smc2_index, "MAX_READ_BYTES", 1), self.assertRaises(ValueError):
                project.read("b")
            self.assertEqual(project.read_bytes, {})
            project.load_oem()
            # The cache cap bounds retained memory via eviction, not total
            # work: reading past it evicts the OEM bytes instead of refusing.
            with patch.object(smc2_index, "MAX_CACHE_BYTES", 10):
                self.assertEqual(project.read("b"), b"123")
                self.assertLessEqual(project._cache_bytes, 10)
                self.assertEqual(project.read("a.oem"), b"<Entity/>")
            self.assertEqual(project.read_bytes, {"a.oem": 9, "b": 3})
