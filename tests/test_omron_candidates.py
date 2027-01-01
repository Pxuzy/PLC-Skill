"""GUID collisions in synthetic projects must never turn into source matches."""

import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_omron_query import SCRIPT, fixture, uid

sys.path.insert(0, str(SCRIPT.parent))
import smc2_query
from smc2_batch import run_batch
from smc2_query import Query, arguments


class CandidateTests(unittest.TestCase):
    lookup = ["var", "xSample", "--scope", "Main", "--name-only"]

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "sample.smc2"

    def prepare(self, count, **extra):
        data = fixture()
        name = f"s/{uid(2)}.xml"
        members = [name] + [f"s/副本{i}/{uid(2)}.xml" for i in range(1, count)]
        data.update({m: data[name] for m in members})
        data.update(extra)
        with ZipFile(self.archive, "w") as archive:
            for path, content in data.items():
                archive.writestr(path, content)
        return members

    def query(self, *args):
        return Query(arguments([str(self.archive), *args])).run()

    def check_candidates(self, result, members, returned):
        cov = result["coverage"]
        self.assertEqual(result["status"], "ambiguous")
        self.assertFalse(cov["result_complete"])
        self.assertEqual((cov["opened"], cov["total_matches"], result["matches"]), (1, 0, []))
        issue, = cov["skipped"]
        self.assertEqual(issue["identity"]["id"], uid(2))
        candidates = issue["candidates"]
        self.assertEqual(candidates["total"], len(members))
        self.assertEqual(candidates["returned"], returned)
        self.assertEqual(candidates["omitted"], len(members) - returned)
        self.assertEqual(candidates["truncated"], returned < len(members))
        self.assertEqual(cov["skipped_truncated"], candidates["truncated"])
        self.assertEqual(len(candidates["members"]), returned)
        self.assertEqual(len(set(candidates["members"])), returned)
        self.assertTrue(set(candidates["members"]) <= set(members))

    def test_three_members_fit_preview_without_claiming_resolution(self):
        members = self.prepare(3)
        self.check_candidates(self.query(*self.lookup), members, 3)

    def test_five_members_are_accounted_for_in_preview_and_full(self):
        members = self.prepare(5)
        preview = self.query(*self.lookup)
        self.check_candidates(preview, members, 3)
        self.check_candidates(self.query(*self.lookup, "--full"), members, 5)
        self.assertFalse(preview["coverage"]["search_complete"])

    def test_same_guid_in_another_oem_is_not_a_candidate(self):
        members = self.prepare(5, **{"other/core.oem": fixture()["s/core.oem"],
                                     f"other/{uid(2)}.xml": "outside"})
        result = self.query(*self.lookup, "--oem", "s/core.oem", "--full")
        self.check_candidates(result, members, 5)
        self.assertNotIn("other/", json.dumps(result))

    def test_extension_must_resolve_to_one_member(self):
        members = self.prepare(3, **{f"s/{uid(2)}.dat": "[SLWD]\n++D=INT\tN=OnlyDat"})
        self.check_candidates(self.query("get", uid(2), "--ext", "xml"), members, 3)
        result = self.query("get", uid(2), "--ext", "dat")
        self.assertEqual(result["status"], "complete")
        self.assertEqual([m["data"]["N"] for m in result["matches"]], ["OnlyDat"])
        self.assertEqual(result["coverage"]["opened"], 2)

    def test_full_candidate_list_obeys_details_budget(self):
        members = self.prepare(40)
        with patch.object(smc2_query, "MAX_DETAILS_BYTES", 1024):
            result = self.query(*self.lookup, "--full")
        cov = result["coverage"]
        self.assertTrue(cov["skipped_truncated"])
        self.assertFalse(cov["result_complete"])
        self.assertLessEqual(len(json.dumps(cov["skipped"], ensure_ascii=False).encode()), 1024)
        count = len(cov["skipped"][0]["candidates"]["members"])
        self.assertGreater(count, 0)
        self.check_candidates(result, members, count)
        self.check_candidates(self.query(*self.lookup, "--full"), members, 40)

    def test_full_candidates_fit_exact_byte_budget_or_report_shortfall(self):
        members = self.prepare(10)
        full = self.query(*self.lookup, "--full")["coverage"]["skipped"]
        budget = len(json.dumps(full, ensure_ascii=False).encode())
        for limit, expected in ((budget, 10), (budget - 1, 9)):
            with patch.object(smc2_query, "MAX_DETAILS_BYTES", limit):
                self.check_candidates(self.query(*self.lookup, "--full"), members, expected)
        with patch.object(smc2_query, "MAX_DETAILS_BYTES", 1):
            out = self.query(*self.lookup, "--full")
            self.assertEqual(out["coverage"]["skipped"], [])
            self.assertTrue(out["coverage"]["skipped_truncated"])
            self.assertFalse(out["coverage"]["result_complete"])

    def test_batch_keeps_preview_and_full_separate_and_can_continue(self):
        members = self.prepare(5)
        jobs = [self.lookup, self.lookup + ["--full"], ["find", "Main"]]
        result = run_batch(self.archive, io.BytesIO(json.dumps(jobs).encode()), arguments, Query)
        self.assertEqual(result["status"], "partial")
        preview, full, found = result["results"]
        self.check_candidates(preview, members, 3)
        self.check_candidates(full, members, 5)
        self.assertEqual(found["status"], "complete")
        self.assertEqual(result["coverage"]["opened"], 1)

    def test_ambiguous_tables_do_not_hide_readable_sibling_bodies(self):
        members = self.prepare(5)
        result = self.query("get", "Main", "--part", "both", "--full")
        self.assertEqual(result["status"], "partial")
        self.assertCountEqual(result["coverage"]["skipped"][0]["candidates"]["members"], members)
        self.assertEqual(result["coverage"]["total_matches"], 4)
        self.assertEqual({row["format"] for row in result["matches"]}, {"st", "ladder"})
        self.assertEqual(result["coverage"]["opened"], 3)
