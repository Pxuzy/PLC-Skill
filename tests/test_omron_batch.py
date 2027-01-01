"""Check the batch CLI against independent calls on a synthetic archive."""

import io
import hashlib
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

    def test_raw_ladder_and_derived_outputs_agree_in_batch_direct_and_export(self):
        source = {"CLs": [{"__type": "LD", "Var": "Real", "X": 0, "Y": 0}],
                  "CLs[0].Var": "Other", "location": "native", "segment": 88,
                  "sketch": "native", "topology": "native", "CMT": "说明" * 3000}
        self.data[f"s/{uid(4)}.xml"] = json.dumps(source, ensure_ascii=False)
        with ZipFile(self.archive, "w") as archive:
            for name, data in self.data.items():
                archive.writestr(name, data)
        jobs = [["draw", uid(4), "--logic", "--full"], ["get", uid(4), "--full"],
                ["text", "Other", "--scope", uid(4), "--full"]]
        result = self.invoke("batch", stdin=json.dumps(jobs).encode())
        self.assertEqual(result["coverage"]["opened"], 2)
        self.assertEqual(result["results"], [self.invoke(*job) for job in jobs])
        draw, get, text = result["results"]
        for out in (draw, get):
            self.assertEqual(out["matches"][0]["segment"], 1)
            self.assertEqual(out["matches"][0]["data"], source)
        self.assertEqual(text["matches"][0]["data"]["field_path"], ["CLs[0].Var"])
        target = self.archive.parent / "local.json"
        summary = self.invoke(*jobs[0], "--export", str(target))
        self.assertEqual(summary["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(json.loads(target.read_bytes()), draw)

    def test_damaged_declaration_cannot_be_cleared_by_successful_xref_body_match(self):
        self.data[f"s/{uid(2)}.xml"] = "[SLWD]\n+GN=VAR\n+D=BOOL\tN=xSample"
        with ZipFile(self.archive, "w") as archive:
            for name, data in self.data.items():
                archive.writestr(name, data)
        result = self.invoke("xref", "xSample", "--scope", "Main", "--full", code=2)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["coverage"]["result_complete"])
        self.assertFalse(result["coverage"]["search_complete"])
        self.assertEqual(result["references"]["status"], "complete")
        gap, = result["declarations"]["coverage"]["skipped"]
        self.assertEqual((gap["location"], gap["code"]), ("L3", "malformed_declaration"))

    def test_scoped_lookup_opens_only_required_members_once(self):
        from smc2_query import Query, arguments

        with smc2_index.Project(self.archive) as project, patch.object(
                ZipFile, "open", autospec=True, side_effect=ZipFile.open) as opened:
            def run(*args):
                result = Query(arguments([str(self.archive), *args])).run(project=project)
                self.assertEqual(result["status"], "complete")
                return result

            run("members", "--full")
            opened.assert_not_called()
            run("find", "Main")
            run("list")
            self.assertEqual(opened.call_count, 1)
            for _ in range(2):
                hit = run("var", "xSample", "--name-only", "--scope", "Main")
                self.assertEqual(hit["matches"][0]["data"]["N"], "xSample")
            self.assertEqual([call.args[1].filename for call in opened.call_args_list],
                             ["s/core.oem", f"s/{uid(2)}.xml"])
            self.assertEqual(hit["coverage"]["read_bytes"],
                             sum(len(self.data[k].encode()) for k in ("s/core.oem", f"s/{uid(2)}.xml")))

    def test_invalid_entry_and_partial_results_do_not_hide_later_queries(self):
        jobs = [["get", "Cycle"], ["batch"], ["--help"], ["var"], ["find", 3],
                ["find", "\ud800"], ["get", "Main", "--part", "both", "--limit", "1"], ["list"]]
        batch = self.invoke("batch", stdin=json.dumps(jobs).encode(), code=2)
        self.assertEqual(batch["status"], "partial")
        self.assertEqual([r["status"] for r in batch["results"]],
                         ["ambiguous", "error", "error", "error", "error", "error", "partial", "complete"])
        self.assertEqual(batch["results"][-1], self.invoke("list"))

    def test_subquery_parameter_errors_point_to_the_real_cause(self):
        jobs = [["get", "Main", "--compact"],
                ["get", "Main", "--full", "--limit", "1"],
                ["get", "Main", "--lines", "bad"],
                ["get", "Main", "--fallback-raw", "raw.zip"],
                ["batch"],
                ["find", "--unknown=fixture-secret"]]
        batch = self.invoke("batch", stdin=json.dumps(jobs).encode(), code=2)
        errors = [r["error"] for r in batch["results"]]
        self.assertEqual([r["status"] for r in batch["results"]], ["error"] * len(jobs))
        self.assertEqual(len(set(errors)), len(jobs))
        self.assertIn("--compact 仅适用于", errors[0])
        self.assertIn("不可同时指定 --limit", errors[1])
        self.assertIn("--lines", errors[2])
        self.assertIn("--fallback-raw 必须配合 --export-st", errors[3])
        self.assertEqual(errors[4], "子查询不能为 batch")
        self.assertIn("请单独运行该子查询核对参数", errors[5])
        self.assertNotIn("fixture-secret", json.dumps(batch))
        self.assertNotIn("batch", errors[0])
        # Standalone parameter errors are JSON receipts on stdout.
        run = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
                              str(self.archive), "get", "Main", "--compact"],
                             capture_output=True, encoding="utf8")
        self.assertEqual(run.returncode, 2)
        self.assertFalse(run.stderr)
        receipt = json.loads(run.stdout)
        self.assertEqual(receipt["status"], "error")
        self.assertIn("--compact 仅适用于", receipt["error"])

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
        for body in (b"[]", b"{}", b"\xff", b"[", b" " * 1048576 + b'[["list"]]'):
            with self.subTest(length=len(body)):
                self.assertEqual(self.invoke("batch", stdin=body, code=2)["status"], "error")
        # Over-limit batches run the first page and report where to resume.
        jobs = [["list"]] * 40
        first = self.invoke("batch", stdin=json.dumps(jobs).encode(), code=2)
        self.assertEqual(first["status"], "partial")
        self.assertEqual(len(first["results"]), 32)
        self.assertEqual(first["coverage"]["next_request"], 32)
        self.assertEqual(first["coverage"]["requests"], 40)
        rest = self.invoke("batch", stdin=json.dumps(jobs[32:]).encode())
        self.assertEqual(rest["status"], "complete")
        self.assertEqual(len(rest["results"]), 8)
        self.archive.unlink()
        self.assertEqual(self.invoke("batch", stdin=b'[["list"]]', code=2)["status"], "error")

    def test_independent_read_counters_keep_global_cache_limit(self):
        # The cache cap bounds retained bytes via eviction: reads past the
        # cap succeed by evicting older members, counters stay independent.
        with smc2_index.Project(self.archive) as project:
            project.load_oem()
            project.read(f"s/{uid(2)}.xml")
            total = project.read_bytes.copy()
            project.begin_query()
            self.assertFalse(project.read_bytes)
            project.load_oem()
            self.assertEqual(list(project.read_bytes), ["s/core.oem"])
            with patch.object(smc2_index, "MAX_CACHE_BYTES", sum(total.values())):
                self.assertTrue(project.read("meta.log"))
                self.assertLessEqual(project._cache_bytes, sum(total.values()))
                project.read(f"s/{uid(2)}.xml")
                self.assertLessEqual(project._cache_bytes, sum(total.values()))
            self.assertEqual(project.read_bytes,
                             {**total, "meta.log": len(project.read("meta.log"))})
            self.assertEqual(project.total_reads, project.read_bytes)

    def test_scoped_export_is_local_exclusive_and_disabled_in_batch(self):
        target = self.archive.parent / "private-output.json"
        job = ["xref", "xSample", "--scope", "Main", "--export", str(target)]
        denied = self.invoke("batch", stdin=json.dumps([job]).encode(), code=2)
        self.assertEqual(denied["results"][0]["status"], "error")
        self.assertFalse(target.exists())
        summary = self.invoke(*job)
        self.assertTrue(summary["exported"])
        self.assertNotIn("xSample", json.dumps(summary))
        self.assertNotIn(target.name, json.dumps(summary))
        data = target.read_bytes()
        self.assertEqual(summary["sha256"], hashlib.sha256(data).hexdigest())
        self.assertNotIn(target.name.encode(), data)
        self.assertEqual(json.loads(data), self.invoke(*job[:-2], "--full"))
        self.assertEqual(self.invoke(*job, code=2)["status"], "error")
        self.assertEqual(data, target.read_bytes())
        inside = self.archive.parent / "bad.json"
        self.archive = self.archive.parent
        self.assertEqual(self.invoke("members", "--export", str(inside), code=2)["status"], "error")
        self.assertFalse(inside.exists())

    def test_full_budget_preserves_a_contiguous_prefix_and_next_offset(self):
        import smc2_query
        def page(offset):
            args = smc2_query.arguments([str(self.archive), "members", "--full", "--offset", str(offset)])
            return smc2_query.Query(args).run()
        expected = page(0)["matches"]
        collected = []
        with patch.object(smc2_query, "MAX_FULL_BYTES", 160):
            while len(collected) < len(expected):
                out = page(len(collected))
                self.assertEqual(out["status"], "partial")
                self.assertFalse(out["coverage"]["result_complete"])
                self.assertTrue(out["matches"])
                collected.extend(out["matches"])
                if len(collected) < len(expected):
                    self.assertEqual(out["coverage"]["next_offset"], len(collected))
                    self.assertTrue(out["coverage"]["output_limited"])
        self.assertEqual(collected, expected)
        with patch.object(smc2_query, "MAX_FULL_BYTES", 1):
            stuck = page(0)
        self.assertEqual(stuck["status"], "partial")
        self.assertTrue(stuck["coverage"]["output_limited"])
        self.assertIsNone(stuck["coverage"]["next_offset"])

    def test_export_rejects_reserved_names_and_alternate_streams(self):
        from smc2_query import arguments, export_json
        for name in ("NUL.json", "copy.dat:other.json", "//host/share/out.json"):
            args = arguments([str(self.archive), "members", "--export", name])
            with patch.object(Path, "resolve", side_effect=AssertionError("unexpected path access")):
                self.assertEqual(export_json(args, {})["status"], "error")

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
