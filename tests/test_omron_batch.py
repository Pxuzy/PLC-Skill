"""Check the batch CLI against independent calls on a synthetic archive."""

import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_omron_query import SCRIPT, fixture, uid

sys.path.insert(0, str(SCRIPT.parent))
import smc2_index


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "示例工程.smc2"
        self.data = fixture()
        with ZipFile(self.archive, "w") as archive:
            for name, raw in self.data.items():
                archive.writestr(name, raw)

    def invoke(self, *args, stdin=None, code=0):
        result = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
                                 str(self.archive), *args], input=stdin, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertFalse(result.stderr)
        self.assertNotIn(self.archive.name.encode(), result.stdout)
        return json.loads(result.stdout)

    def test_batch_matches_standalone_results_and_counts_unique_members(self):
        jobs = [["find", "Main"], ["get", "Main", "--part", "both"],
                ["var", "中文", "--scope", "Main"], ["text", "xSample", "--scope", "Main"],
                ["members", ".oem"], ["get", "Main", "--part", "both"], ["find", "absent"]]
        before = self.archive.read_bytes()
        batch = self.invoke("batch", stdin=json.dumps(jobs, ensure_ascii=False).encode())
        self.assertEqual(batch["status"], "complete")
        self.assertEqual(batch["results"], [self.invoke(*job) for job in jobs])
        self.assertEqual(batch["coverage"]["opened"], 4)
        self.assertEqual(batch["coverage"]["read_bytes"], batch["results"][1]["coverage"]["read_bytes"])
        self.assertEqual(before, self.archive.read_bytes())
        self.assertEqual(list(self.archive.parent.iterdir()), [self.archive])

    def test_invalid_entry_and_partial_results_do_not_hide_later_queries(self):
        jobs = [["get", "Cycle"], ["batch"], ["--help"], ["var"], ["find", 3],
                ["find", "\ud800"], ["get", "Main", "--part", "both", "--limit", "1"], ["list"]]
        batch = self.invoke("batch", stdin=json.dumps(jobs).encode(), code=2)
        self.assertEqual(batch["status"], "partial")
        self.assertEqual([r["status"] for r in batch["results"]],
                         ["ambiguous", "error", "error", "error", "error", "error", "partial", "complete"])
        self.assertEqual(batch["results"][-1], self.invoke("list"))

    def test_invalid_search_options_give_safe_guidance_and_allow_later_queries(self):
        invalid = "fixture/" + self.archive.name
        jobs = [["var", "xSample", "--all", "--type", "Program"],
                ["text", "xSample", "--all", "--type", invalid],
                ["text", "xSample", "--all", "--name-only"],
                ["find", "--unknown=" + invalid]]
        failed = self.invoke("batch", stdin=json.dumps(jobs).encode(), code=2)
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["coverage"]["opened"], 0)
        self.assertEqual([r["status"] for r in failed["results"]], ["error"] * len(jobs))
        for result, role in zip(failed["results"], ("Variables", "PouBody")):
            self.assertIn(role, result["error"])
            self.assertIn("--scope-type", result["error"])
        self.assertIn("--name-only", failed["results"][2]["error"])
        self.assertIn("var", failed["results"][2]["error"])

        valid = ["var", "xSample", "--scope", "Main", "--scope-type", "Program", "--name-only"]
        mixed = self.invoke("batch", stdin=json.dumps(jobs + [valid]).encode(), code=2)
        self.assertEqual(mixed["status"], "partial")
        self.assertEqual(mixed["results"], failed["results"] + [self.invoke(*valid)])

    def test_switching_oems_preserves_the_selected_tree(self):
        with ZipFile(self.archive, "a") as archive:
            archive.writestr("other/core.oem", f'<Entity name="Main" type="Program" id="{uid(40)}"/>')
        first = ["find", "Main", "--oem", "s/core.oem"]
        second = ["find", "Main", "--oem", "other/core.oem"]
        jobs = [first, second, ["find", "Main"], first]
        batch = self.invoke("batch", stdin=json.dumps(jobs).encode(), code=2)
        results = batch["results"]
        self.assertEqual(results[2]["status"], "ambiguous")
        self.assertEqual(results[0], results[3])
        self.assertEqual(results[0]["matches"][0]["id"], uid(1))
        self.assertEqual(results[1]["matches"][0]["id"], uid(40))
        self.assertEqual(batch["coverage"]["opened"], 2)

    def test_invalid_input_and_missing_archive(self):
        for body in (b"[]", b"{}", b"\xff", b"[", b" " * 1048576 + b'[["list"]]',
                     json.dumps([["list"]] * 33).encode()):
            with self.subTest(length=len(body)):
                self.assertEqual(self.invoke("batch", stdin=body, code=2)["status"], "error")
        self.archive.unlink()
        self.assertEqual(self.invoke("batch", stdin=b'[["list"]]', code=2)["status"], "error")

    def test_independent_read_counters_keep_global_cache_limit(self):
        with smc2_index.Project(self.archive) as project:
            project.load_oem()
            project.read(f"s/{uid(2)}.xml")
            total = project.read_bytes.copy()
            project.begin_query()
            self.assertFalse(project.read_bytes)
            project.load_oem()
            self.assertEqual(list(project.read_bytes), ["s/core.oem"])
            with patch.object(smc2_index, "MAX_CACHE_BYTES", sum(total.values())):
                with self.assertRaisesRegex(ValueError, "超限"):
                    project.read("meta.log")
                project.read(f"s/{uid(2)}.xml")
            self.assertEqual(project.read_bytes, total)
            self.assertEqual(project.total_reads, total)

    def test_output_limit_reports_first_unreturned_request(self):
        import smc2_batch
        import smc2_query

        jobs = [["list"], ["get", "Main", "--part", "both"], ["find", "Main"]]
        with patch.object(smc2_batch, "MAX_OUTPUT_BYTES", 2500):
            out = smc2_batch.run_batch(self.archive, io.BytesIO(json.dumps(jobs).encode()),
                                       smc2_query.arguments, smc2_query.Query)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["results"], [self.invoke("list")])
        self.assertEqual(out["coverage"]["next_request"], 1)
        self.assertLessEqual(len(json.dumps(out, ensure_ascii=False).encode()), 2500)
