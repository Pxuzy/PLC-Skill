"""Run with python -B -m unittest discover -s tests from the repository root."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from tools import package_skills


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "plc-code-explainer" / "scripts"))

from make_manifest import ManifestError, make_manifest
from survey_program import scan
from validate_handbook import main as validate_handbook


class StandalonePackages(unittest.TestCase):
    def test_accepts_optional_mit_license(self):
        with TemporaryDirectory() as temp, patch.object(package_skills, "DIST", Path(temp)):
            skill = Path(temp) / "demo"
            skill.mkdir()
            license_text = (ROOT / "skills/plc-omron-code-locator/LICENSE").read_bytes()
            (skill / "LICENSE").write_bytes(license_text)
            with patch.object(package_skills, "SKILLS", Path(temp)):
                for metadata in ("", "license: MIT\n"):
                    with self.subTest(metadata=metadata):
                        manifest = "---\nname: demo\ndescription: Example\n" + metadata + "---\n\nBody\n"
                        (skill / "SKILL.md").write_bytes(manifest.encode("utf-8"))
                        with redirect_stdout(io.StringIO()):
                            package_skills.package(skill)
                        with ZipFile(Path(temp) / "demo.zip") as archive:
                            self.assertEqual(archive.read("demo/SKILL.md"), manifest.encode("utf-8"))
                            self.assertEqual(archive.read("demo/LICENSE"), license_text)

    def test_rejects_invalid_licensed_metadata_and_local_material_before_replacing_zip(self):
        with TemporaryDirectory() as temp, patch.object(package_skills, "DIST", Path(temp)):
            skill = Path(temp) / "demo"
            (skill / "references").mkdir(parents=True)
            header = "---\nname: demo\ndescription: Example\nlicense: MIT\n---\n"
            (skill / "SKILL.md").write_text(header, encoding="utf-8")
            (skill / "LICENSE").write_bytes((ROOT / "skills/plc-omron-code-locator/LICENSE").read_bytes())
            target = Path(temp) / "demo.zip"
            target.write_bytes(b"original")
            invalid_headers = (
                header.replace("license: MIT", "license: Apache-2.0"),
                header.replace("license: MIT", "license: mit"),
                header.replace("license: MIT", 'license: "MIT"'),
                header.replace("license: MIT", "license:"),
                header.replace("license: MIT", " license: MIT"),
                header.replace("license: MIT", "license: MIT\nlicense: MIT"),
                header.replace("license: MIT", "license: MIT\nmetadata:\n  author: Example"),
                header.replace("license: MIT", "license: MIT\nauthor: Example"),
                header.replace("description: Example\nlicense: MIT", "license: MIT\ndescription: Example"),
                header.replace("name: demo", "name: other"),
                header.replace("description: Example", "description:"),
                header[:-4],
                "---\nname: demo\n",
            )
            with patch.object(package_skills, "SKILLS", Path(temp)):
                cases = [("SKILL.md", value) for value in invalid_headers] + [
                    ("references/notes.md", "Q:" + "/workspace/sample.smc2"),
                    ("references/notes.md", "person" + "@example.invalid"),
                    ("references/notes.md", "api_key" + "=demo_value"),
                    ("agents/settings.yaml", "enabled: true"),
                    ("notes.md", "Example"),
                    ("references/notes.yaml", "Example"),
                ]
                for filename, content in cases:
                    with self.subTest(filename=filename, content=content):
                        path = skill / filename
                        path.parent.mkdir(exist_ok=True)
                        path.write_text(content, encoding="utf-8")
                        with self.assertRaises(ValueError):
                            package_skills.package(skill)
                        self.assertEqual(target.read_bytes(), b"original")
                        self.assertEqual(list(Path(temp).glob("*.tmp")), [])
                        path.unlink()
                        (skill / "SKILL.md").write_text(header, encoding="utf-8")

    def test_each_archive_contains_only_its_own_skill(self):
        with TemporaryDirectory() as temp, patch.object(package_skills, "DIST", Path(temp)):
            for name in ("plc-code-explainer", "plc-omron-code-locator"):
                skill = ROOT / "skills" / name
                with redirect_stdout(io.StringIO()):
                    package_skills.package(skill)
                with ZipFile(Path(temp) / f"{name}.zip") as archive:
                    paths = archive.namelist()
                    self.assertEqual([p for p in paths if p.endswith("/SKILL.md")], [f"{name}/SKILL.md"])
                    self.assertIn(f"{name}/LICENSE", paths)
                    self.assertEqual(archive.comment, b"")
                    for path in paths:
                        entry = archive.getinfo(path)
                        self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                        self.assertFalse(entry.extra or entry.comment)
                        self.assertTrue(path.startswith(f"{name}/"))
                        self.assertFalse(set(Path(path).parts) & {".ai", "__pycache__", ".git"})
                        self.assertEqual(archive.read(path), (ROOT / "skills" / path).read_bytes())

    def test_rejects_extra_metadata_and_local_material_before_replacing_zip(self):
        with TemporaryDirectory() as temp, patch.object(package_skills, "DIST", Path(temp)):
            skill = Path(temp) / "demo"
            (skill / "references").mkdir(parents=True)
            header = "---\nname: demo\ndescription: Example\n---\n"
            (skill / "SKILL.md").write_text(header, encoding="utf-8")
            (skill / "LICENSE").write_text("Example", encoding="utf-8")
            target = Path(temp) / "demo.zip"
            target.write_bytes(b"original")
            with patch.object(package_skills, "SKILLS", Path(temp)):
                for filename, content in (
                    ("SKILL.md", header[:-4] + "metadata:\n  author: Example\n---\n"),
                    ("references/notes.md", "Q:" + "/workspace/sample.smc2"),
                    ("references/notes.md", "person" + "@example.invalid"),
                    ("references/notes.md", "api_key" + "=demo_value"),
                    ("agents/settings.yaml", "enabled: true"),
                ):
                    with self.subTest(filename=filename):
                        path = skill / filename
                        path.parent.mkdir(exist_ok=True)
                        path.write_text(content, encoding="utf-8")
                        with self.assertRaises(ValueError):
                            package_skills.package(skill)
                        self.assertEqual(target.read_bytes(), b"original")
                        path.unlink()
                        (skill / "SKILL.md").write_text(header, encoding="utf-8")


class SourceUnits(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "export.st"

    def test_plain_st_units_keep_source_ranges(self):
        self.source.write_text(
            "PROGRAM Record\n(*\nPROGRAM Comment\n*)\na := 1;\nEND_PROGRAM\n\n"
            "FUNCTION_BLOCK Display\nb := a;\nEND_FUNCTION_BLOCK\n"
            "FUNCTION Read : INT\nRead := b;\nEND_FUNCTION\n", encoding="utf-8")
        original = self.source.read_bytes()
        for pattern in ("auto", "pou"):
            units = make_manifest(self.source, pattern)["units"]
            self.assertEqual([(u["id"], u["start"], u["end"]) for u in units],
                             [("Record", 1, 6), ("Display", 8, 10), ("Read", 11, 13)])
        self.assertEqual(set(scan(self.source, "auto", 5)["pous"]), {"Record", "Display", "Read"})
        self.assertEqual(self.source.read_bytes(), original)

    def test_export_headers_take_precedence(self):
        self.source.write_text("[A]\nPROGRAM A\nEND_PROGRAM\n[B]\nPROGRAM B\nEND_PROGRAM\n", encoding="utf-8")
        units = make_manifest(self.source, "auto")["units"]
        self.assertEqual([(u["id"], u["start"]) for u in units], [("A", 1), ("B", 4)])

    def test_auto_accepts_one_visible_st_declaration(self):
        for header in ("FUNCTION_BLOCK 轴控制", "PROGRAM 轴控制", "FUNCTION 轴控制 : BOOL"):
            self.source.write_text(f"{header}\n(*\nPROGRAM 假头\n*)\n轴控制 := TRUE;\n", encoding="utf-8")
            for mode in ("auto", "pou"):
                units = make_manifest(self.source, mode)["units"]
                self.assertEqual([(u["id"], u["start"], u["end"]) for u in units], [("轴控制", 1, 5)])
        self.source.write_text("(*\nPROGRAM 假头\n*)\n", encoding="utf-8")
        with self.assertRaises(ManifestError):
            make_manifest(self.source, "auto")
        self.source.write_text("[主单元]\nPROGRAM 别名\nEND_PROGRAM", encoding="utf-8")
        self.assertEqual(make_manifest(self.source, "auto")["units"][0]["id"], "主单元")

    def test_survey_keeps_initializers_and_named_arguments_out_of_writes(self):
        self.source.write_text(
            "FUNCTION_BLOCK 轴控制\nVAR CONSTANT 步号 : INT := 0; END_VAR VAR_OUTPUT\n"
            "状态 AT %Q0.1 : BOOL := FALSE; 表 : ARRAY[0..1] OF INT := [1,2];\n"
            "a, b : INT := 1; 配置 : Config := (IN := 2); END_VAR 步号 := 1;\n"
            "(* VAR x : BOOL := TRUE; *) IF ok THEN 状态 := TRUE; x := 'a := 2; ('; END_IF;\n"
            "定时器(\n IN := F(A := ok), (* ) *)\n Q => Done); SET(Y1, TRUE); RSET(Y2); OUT(Y3);\n"
            "END_FUNCTION_BLOCK\n", encoding="utf-8")
        data = scan(self.source, "auto", 5)
        self.assertEqual([(s["target"], s["line"]) for s in data["initializers"]],
                         [("步号", 2), ("状态", 3), ("表", 3), ("a", 4), ("b", 4), ("配置", 4)])
        self.assertEqual([(s["formal"], s["operator"], s["line"]) for s in data["arguments"]],
                         [("IN", ":=", 7), ("A", ":=", 7), ("Q", "=>", 8)])
        self.assertEqual([(s["target"], s["line"]) for s in data["write_sites"]],
                         [("步号", 4), ("状态", 5), ("x", 5), ("Y1", 8), ("Y2", 8), ("Y3", 8)])
        self.assertEqual(data["addresses"]["%Q"], ["%Q0.1"])
        self.assertEqual(data["calls"]["定时器"], 1)

    def test_survey_cross_unit_writes_only_count_runtime_sites(self):
        self.source.write_text(
            "// NETWORK 1\nVAR X : INT := 5; END_VAR fb(X := 1); a := 1;\n"
            "// NETWORK 2\nX := 2; a := 2; (* unclosed", encoding="utf-8")
        data = scan(self.source, "auto", 5)
        self.assertEqual(data["cross_unit_writes"], {"A": ["POU.N1", "POU.N2"]})
        self.assertTrue(data["lexical_errors"])

    def test_duplicate_names_remain_ambiguous(self):
        self.source.write_text("PROGRAM X\nEND_PROGRAM\n" * 2, encoding="utf-8")
        with self.assertRaisesRegex(ManifestError, "单元 id 重复"):
            make_manifest(self.source, "pou")


class HandbookAnchors(unittest.TestCase):
    def test_chapter_before_emoji_with_both_line_endings(self):
        example = ROOT / "skills/plc-code-explainer/references/example-block-handbook.md"
        text = example.read_text(encoding="utf-8").replace(
            "## 一、整体功能与关键变量", '<a id="ch1"></a>\n\n## 一、工程与边界')
        with TemporaryDirectory() as temp:
            doc = Path(temp) / "check.md"
            for ending in ("\n", "\r\n"):
                doc.write_bytes(text.replace("\n", ending).encode())
                with redirect_stdout(io.StringIO()) as log:
                    code = validate_handbook([str(doc)])
                self.assertEqual(code, 0, log.getvalue())
            doc.write_bytes(text.replace('id="ch1"', 'id="unknown"').encode())
            with redirect_stdout(io.StringIO()) as log:
                self.assertEqual(validate_handbook([str(doc)]), 1)
            self.assertIn("章节标题缺少匹配锚点", log.getvalue())


class ExplainerHandbook(unittest.TestCase):
    skill = ROOT / "skills/plc-code-explainer"

    def test_nested_old_code_does_not_break_a_closed_branch(self):
        from block_layout import single_closed_structure

        source = """IF enabled THEN
    (* IF legacy THEN
        (* old result *)
    END_IF; *)
    message := 'END_IF; // not a comment';
    end_position := 0;
    IF ready THEN
        run := TRUE;
    END_IF;
END_IF;"""
        self.assertTrue(single_closed_structure(source))
        self.assertFalse(single_closed_structure(source + "\nrun := FALSE;"))
        self.assertFalse(single_closed_structure(source + " run := FALSE;"))
        self.assertFalse(single_closed_structure(source + "\n" + source))
        self.assertFalse(single_closed_structure(source + "\n(* unclosed"))
        self.assertFalse(single_closed_structure(source.replace("    END_IF;\nEND_IF;", "    END_FOR;\nEND_IF;")))

    def test_local_example_teaches_the_complete_fixture(self):
        from check_local_explanation import main as check_local

        doc = self.skill / "references/example-local-ton.md"
        source = ROOT / "evals/fixtures/local-explanation/ton-state.st"
        with redirect_stdout(io.StringIO()) as log:
            rc = check_local([str(doc), "--source", str(source)])
        self.assertEqual(rc, 0, log.getvalue())
