"""Small query views must retain source boundaries, paging and failure evidence."""
from contextlib import redirect_stderr
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_omron_query import SCRIPT, fixture, uid

sys.path.insert(0, str(SCRIPT.parent))
from smc2_batch import run_batch
from smc2_query import Query, arguments


class WindowTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "offline.smc2"
        self.files = fixture()
        self.body = f"s/{uid(3)}.xml"
        self.files[self.body] = (
            "<StructuredTextModel><Text>before&#13;&#10;xSample := TRUE;&#13;gap\n"
            "y := xSample;\nafter\nother\nlast\n// xSample</Text>"
            "<Text>xSample\nend</Text></StructuredTextModel>")

    def pack(self, path):
        with ZipFile(path, "w") as z:
            for key, value in self.files.items():
                z.writestr(key, value)

    def query(self, *args):
        self.pack(self.archive)
        result = Query(arguments([str(self.archive), *args])).run()
        self.assertNotIn(str(self.archive.parent), json.dumps(result, ensure_ascii=False))
        return result

    def test_lines_preserve_breaks_and_never_splice_models(self):
        out = self.query("get", uid(3), "--lines", "1:2")
        self.assertEqual(out["status"], "complete")
        self.assertEqual(out["query"]["part"], "body")
        self.assertEqual([(m["data"]["text"], m["data"]["total_lines"]) for m in out["matches"]],
                         [("before\r\nxSample := TRUE;", 8), ("xSample\nend", 2)])
        self.assertTrue(out["coverage"]["result_complete"])
        self.assertEqual(len({m["location"] for m in out["matches"]}), 2)
        first = out["matches"][0]["data"]
        self.assertEqual((first["start_line"], first["end_line"]), (1, 2))
        self.assertEqual(first["total_characters"], len(first["text"]))
        self.assertFalse(first["truncated"])

    def test_lines_report_missing_range_ladder_and_clipping(self):
        out = self.query("get", "Main", "--lines", "7:10")
        self.assertEqual(out["status"], "partial")
        self.assertFalse(out["coverage"]["result_complete"])
        self.assertEqual({i["code"] for i in out["coverage"]["skipped"]},
                         {"line_range_clipped", "line_range_missing", "unsupported"})
        only, = out["matches"]
        self.assertEqual((only["data"]["text"], only["data"]["end_line"]), ("last\n// xSample", 8))
        self.assertEqual(self.query("get", uid(4), "--lines", "1:2")["status"], "unsupported")
        out = self.query("get", uid(3), "--lines", "100:101")
        self.assertFalse(out["matches"])
        self.assertFalse(out["coverage"]["result_complete"])
        out = self.query("get", uid(3), "--lines", "1:1", "--chars", "3")
        self.assertTrue(out["coverage"]["truncated"])
        self.assertEqual(out["matches"][0]["data"]["text"], "bef")

    def test_context_merges_current_page_only_and_keeps_field_boundaries(self):
        args = ("text", "xSample", "--scope", "Main", "--context", "1")
        out = self.query(*args, "--limit", "2")
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["coverage"]["next_offset"], 2)
        window, = out["contexts"]
        self.assertEqual((window["start_line"], window["end_line"], window["hit_lines"]), (1, 5, [2, 4]))
        self.assertEqual(window["text"], "before\r\nxSample := TRUE;\rgap\ny := xSample;\nafter")
        self.assertEqual(window["match_indices"], [0, 1])
        self.assertNotIn("other", json.dumps(out))
        page = self.query(*args, "--offset", "2", "--compact")
        self.assertEqual([w["text"] for w in page["contexts"]],
                         ["last\n// xSample", "xSample\nend", "xSample", "// { }\nheld:=xSample;", "xSample"])
        self.assertEqual([w["match_indices"] for w in page["contexts"]], [[i] for i in range(5)])
        self.assertFalse(page["coverage"]["result_complete"])
        self.assertFalse(page["coverage"]["has_more"])

    def test_context_truncation_does_not_hide_hits_or_change_search_counts(self):
        self.files[self.body] = "<StructuredTextModel><Text>" + "a" * 5000 + "\nxSample</Text></StructuredTextModel>"
        args = ("text", "xSample", "--scope", uid(3), "--compact", "--chars", "20")
        out = self.query(*args, "--context", "1")
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["coverage"]["search_complete"])
        self.assertTrue(out["coverage"]["truncated"])
        self.assertFalse(out["coverage"]["result_complete"])
        self.assertEqual(out["contexts"][0]["text"], "a" * 20)
        self.assertTrue(out["contexts"][0]["truncated"])
        self.assertEqual(out["matches"][0]["data"]["text"], "xSample")
        self.files[self.body] = self.files[self.body].replace("\nxSample", " xSample")
        hit, = self.query(*args)["matches"]
        self.assertEqual(hit["data"]["excerpt"]["hit_column"], 5002)
        self.assertTrue(hit["data"]["truncated"])

    def test_compact_xref_reports_page_roles_not_total_and_keeps_sources(self):
        args = ("xref", "xSample", "--scope", "Main")
        full = self.query(*args, "--full")
        compact = self.query(*args, "--compact", "--context", "0")
        self.assertNotIn("compact", full["query"])
        self.assertNotIn("contexts", full["references"])
        self.assertEqual(compact["coverage"]["binding"], "unverified")
        self.assertTrue(compact["coverage"]["search_complete"])
        self.assertFalse(compact["coverage"]["result_complete"])
        self.assertEqual(compact["coverage"]["returned_roles"],
                         {"assignment_candidate": 1, "code": 2, "comment": 1, "contact": 1})
        ref = compact["references"]
        self.assertEqual(ref["coverage"]["total_matches"], full["references"]["coverage"]["total_matches"])
        self.assertEqual((ref["coverage"]["returned"], ref["coverage"]["next_offset"]), (5, 5))
        self.assertEqual(len(ref["sources"]), 2)
        for m, original in zip(ref["matches"], full["references"]["matches"]):
            source = ref["sources"][m["source"]]
            self.assertEqual((source["member"], source["identity"], m["location"]),
                             (original["member"], original["identity"], original["location"]))
        self.assertEqual(len(ref["contexts"]), 5)
        self.assertNotIn("contexts", compact["declarations"])
        self.assertLess(len(json.dumps(compact)), len(json.dumps(full)))

    def test_compact_variables_use_actual_group_and_do_not_clip_because_of_raw(self):
        self.files[f"s/{uid(2)}.xml"] += "\tG=VAR_OUTPUT\tIV=TRUE\tOther=" + "x" * 5000
        out = self.query("var", "xSample", "--name-only", "--scope", "Main", "--compact")
        self.assertEqual(out["status"], "complete")
        data = out["matches"][0]["data"]
        self.assertEqual((data["N"], data["D"], data["group"], data["IV"], data["AT"], data["comment"]),
                         ("xSample", "BOOL", "VAR_OUTPUT", "TRUE", "%I0.00", "中文 说明"))
        self.assertFalse(set(data) & {"raw", "G", "GN", "Other"})
        self.assertEqual(data["matched_fields"], ["N"])
        self.assertTrue(out["coverage"]["result_complete"])

    def test_compact_keeps_uncertainty_and_authorized_provenance(self):
        out = self.query("text", "never", "--all", "--compact")
        self.assertFalse(out["coverage"]["search_complete"])
        self.assertEqual({i["status"] for i in out["coverage"]["skipped"]}, {"partial", "encrypted"})
        amb = self.query("text", "never", "--scope", "Cycle", "--compact")
        self.assertEqual(amb["status"], "ambiguous")
        self.assertEqual({m["identity"]["id"] for m in amb["matches"]}, {uid(3), uid(4)})
        copy = self.archive.with_name("authorized.smc2")
        self.pack(copy)
        out = self.query("xref", "xSample", "--scope", "Main", "--compact", "--authorized-copy", str(copy))
        self.assertIn("source", out)
        self.assertNotIn(copy.name, json.dumps(out))
        self.assertEqual(out["references"]["sources"][0]["member"], self.body)

    def test_options_are_bounded_and_batch_cannot_write(self):
        self.pack(self.archive)
        for flags in [
                ["get", "Main", "--compact"], ["text", "a", "--all", "--compact", "--full"],
                ["text", "a", "--all", "--context", "-1"], ["text", "a", "--all", "--context", "51"],
                ["var", "a", "--all", "--context", "1"], ["get", "--all", "--lines", "2:3"],
                ["get", "Main", "--lines", "1:2", "--part", "variables"],
                ["get", "Main", "--lines", "1:2", "--export-st", "x.st"],
                ["text", "a", "--all", "--context", "1", "--export", "x.json"],
                *[["get", "Main", "--lines", bad] for bad in ("0:1", "1", "3:2", "1:501", "1:")]]:
            with self.subTest(flags=flags), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                arguments([str(self.archive), *flags])
        jobs = [["get", uid(3), "--lines", "1:1"],
                ["text", "xSample", "--scope", uid(3), "--compact", "--context", "1"]]
        out = run_batch(self.archive, BytesIO(json.dumps(jobs).encode()), arguments, Query)
        self.assertEqual(out["status"], "complete")
        self.assertEqual(len(out["results"][1]["contexts"]), 3)
        self.assertEqual(list(self.archive.parent.iterdir()), [self.archive])
