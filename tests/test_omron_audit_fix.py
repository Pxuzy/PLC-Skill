"""Deep-audit fixes: export repository refusal, large-project limits,
streamed raw paging, xref summary, export landing flags.

Synthetic fixtures only; no real project data.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/plc-omron-code-locator/scripts/smc2_query.py"
sys.path.insert(0, str(ROOT / "skills/plc-omron-code-locator/scripts"))

import smc2_index
from smc2_index import Project
from smc2_query import Query, arguments


def uid(n):
    return str(UUID(int=n))


OEM = (f'<sysmac><Entity id="{uid(1)}" type="Device" name="Ctrl"><ChildEntities>'
       f'<Entity id="{uid(2)}" type="Program" name="Main"><ChildEntities>'
       f'<Entity id="{uid(3)}" type="Variables" name="Vars"/>'
       f'<Entity id="{uid(4)}" type="PouBody" name="Body"/>'
       f'</ChildEntities></Entity></ChildEntities></Entity></sysmac>')
FILES = {
    "s/core.oem": OEM,
    f"s/{uid(3)}.slwd": "VAR\n\tN=uint1\tD=UINT\tG=VAR\n",
    f"s/{uid(4)}.xml": "<StructuredTextModel><Text>uint1 := 1;</Text></StructuredTextModel>",
    "s/notes.log": "alpha=1\npassword=synthetic-secret\nomega\n",
}


class AuditFixTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "project.smc2"
        self.pack(FILES)

    def pack(self, files, archive=None):
        with ZipFile(archive or self.archive, "w", compression=ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)

    def run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
             str(self.archive), *args],
            capture_output=True, text=True, timeout=60)
        self.assertFalse(proc.stderr)
        return proc.returncode, json.loads(proc.stdout)

    def test_export_json_refused_inside_git_repository(self):
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        code, out = self.run_cli("list", "--export", str(repo / "leak.json"))
        self.assertEqual(code, 2)
        self.assertFalse(out["exported"])
        self.assertEqual(out["code"], "export_refused")
        self.assertIn("Git 仓库", out["error"])
        self.assertIn("../exports/", out["error"])
        self.assertFalse((repo / "leak.json").exists())
        # Nested subdirectory of the worktree is refused too.
        nested = repo / "sub"
        nested.mkdir()
        code, out = self.run_cli("list", "--export", str(nested / "leak.json"))
        self.assertEqual(code, 2)
        self.assertFalse((nested / "leak.json").exists())

    def test_export_refused_inside_bare_repository(self):
        bare = self.root / "mirror.git"
        (bare / "objects").mkdir(parents=True)
        (bare / "refs").mkdir()
        (bare / "HEAD").write_text("ref: refs/heads/main\n")
        code, out = self.run_cli("list", "--export", str(bare / "leak.json"))
        self.assertEqual(code, 2)
        self.assertEqual(out["code"], "export_refused")
        self.assertFalse((bare / "leak.json").exists())
        # A plain folder that merely ends in .git is not a repository.
        plain = self.root / "notes.git"
        plain.mkdir()
        code, out = self.run_cli("list", "--export", str(plain / "ok.json"))
        self.assertEqual(code, 0)
        self.assertTrue((plain / "ok.json").exists())

    def test_batch_oversized_query_string_rejected_fast(self):
        import io
        from smc2_batch import run_batch
        from smc2_query import Query
        jobs = json.dumps([["find", "x" * 100_000], ["list"]])
        out = run_batch(self.archive, io.BytesIO(jobs.encode()),
                        arguments, lambda args: Query(args))
        self.assertEqual(out["results"][0]["status"], "error")
        self.assertIn("单条子查询过长", out["results"][0]["error"])
        self.assertNotIn("x" * 100, json.dumps(out))
        self.assertEqual(out["results"][1]["status"], "complete")

    def test_raw_redaction_has_own_partial_reason(self):
        code, out = self.run_cli("raw", "notes.log")
        self.assertEqual(out["status"], "partial")
        self.assertIn("redacted", out["partial_reasons"])
        self.assertNotIn("partial_parse", out["partial_reasons"])
        self.assertNotIn("synthetic-secret", json.dumps(out))
        self.assertIn("[redacted]", out["matches"][0]["data"]["text"])

    def test_export_json_landing_flags_without_path_echo(self):
        real = self.root / "real"
        real.mkdir()
        code, out = self.run_cli("list", "--export", str(real / "plain.json"))
        self.assertEqual(code, 0)
        self.assertTrue(out["exported"])
        self.assertFalse(out["landing"]["parent_symlink_resolved"])
        self.assertNotIn(str(self.root), json.dumps(out))
        link = self.root / "link"
        link.symlink_to(real)
        code, out = self.run_cli("list", "--export", str(link / "via-link.json"))
        self.assertEqual(code, 0)
        self.assertTrue(out["landing"]["parent_symlink_resolved"])
        self.assertTrue((real / "via-link.json").exists())
        self.assertNotIn(str(self.root), json.dumps(out))

    def test_large_project_shapes_no_longer_refused(self):
        many = self.root / "many.smc2"
        files = {"s/core.oem": OEM}
        files.update({f"s/m{i}.xml": "<x/>" for i in range(6000)})
        self.pack(files, many)
        with Project(many) as project:
            self.assertEqual(len(project.members), 6001)
            project.load_oem()
        big_oem = self.root / "big-oem.smc2"
        padded = OEM.replace("</sysmac>", "<!--" + "x" * (9 * 1024 * 1024) + "--></sysmac>")
        self.pack({"s/core.oem": padded}, big_oem)
        with Project(big_oem) as project:
            project.load_oem()
            self.assertEqual(len(project.entities), 4)

    def test_entry_and_name_budgets_still_bound_index(self):
        with patch.object(smc2_index, "MAX_ENTRIES", 3):
            with self.assertRaisesRegex(ValueError, "拆分工程"):
                with Project(self.archive):
                    pass
        with patch.object(smc2_index, "MAX_NAME_CHARS", 10):
            with self.assertRaisesRegex(ValueError, "拆分工程"):
                with Project(self.archive):
                    pass

    def test_oversized_raw_streams_masked_pages(self):
        # Patch the full-read cap down so the synthetic member is oversized.
        with patch.object(smc2_index, "MAX_READ_BYTES", 16):
            args = arguments([str(self.archive), "raw", "notes.log", "--chars", "12"])
            out = Query(args).run()
            self.assertEqual(out["status"], "partial")
            self.assertIn("oversized_member", out["partial_reasons"])
            self.assertIn("redacted", out["partial_reasons"])
            data = out["matches"][0]["data"]
            self.assertEqual(data["text"], "alpha=1\npass")
            self.assertEqual(out["coverage"]["next_offset"], 12)
            self.assertEqual(data["structured_text"], "")
            # Second page: the secret value stays masked even though its
            # key was on the previous page.
            args = arguments([str(self.archive), "raw", "notes.log",
                              "--chars", "100", "--offset", "12"])
            out = Query(args).run()
            text = out["matches"][0]["data"]["text"]
            self.assertNotIn("synthetic-secret", text)
            self.assertIn("[redacted]", text)
            self.assertIn("omega", text)
            self.assertIsNone(out["coverage"]["next_offset"])

    def test_read_text_window_binary_refused_early(self):
        binary = self.root / "binary.smc2"
        self.pack({"s/core.oem": OEM, "s/blob.dat": b"\x00\x01" + b"x" * 100000}, binary)
        with Project(binary) as project:
            page = project.read_text_window("s/blob.dat", 0, 100)
            self.assertTrue(page["binary"])
            self.assertEqual(page["text"], "")

    def test_xref_top_level_summary(self):
        sys.path.insert(0, str(ROOT / "tests"))
        from test_omron_query import fixture
        self.pack(fixture())
        code, out = self.run_cli("xref", "xSample", "--scope", "Main")
        for side in ("declarations", "references"):
            self.assertEqual(out["summary"][side]["total_matches"],
                             out[side]["coverage"]["total_matches"])
            self.assertEqual(out["summary"][side]["returned"],
                             len(out[side]["matches"]))
            self.assertGreater(out["summary"][side]["total_matches"], 0)
        self.assertEqual(out["summary"]["total_matches"],
                         out["coverage"]["total_matches"])
        self.assertEqual(out["summary"]["returned"], out["coverage"]["returned"])


if __name__ == "__main__":
    unittest.main()
