"""Synthetic comparison protocol tests, not Sysmac Studio ground truth."""

import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
QUERY = ROOT / "skills/plc-omron-code-locator/scripts/smc2_query.py"
CHECKER = QUERY.with_name("verify_omron_ladder.py")
sys.path.insert(0, str(QUERY.parent))

import verify_omron_ladder as verify


class LadderReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Gate -> (B || C) -> two outputs. Source order is not physical order.
        branch = {"CLs": [{"__type": "ST", "X": 2, "Y": 0, "Var": "Out1"},
                          {"__type": "LD", "X": 1, "Y": 0, "Var": "B"},
                          {"__type": "LD", "X": 0, "Y": 0, "Var": "Gate"},
                          {"__type": "LD", "X": 1, "Y": 1, "Var": "C"},
                          {"__type": "ST", "X": 2, "Y": 1, "Var": "Out2"}],
                  "VLs": [{"X": 1, "Y": 0}, {"X": 2, "Y": 0}]}
        simple = {"CLs": [{"__type": "LD", "X": 0, "Y": 0, "Var": "Start"},
                          {"__type": "ST", "X": 1, "Y": 0, "Var": "Lamp"}]}
        unknown = {"CLs": [{"__type": "unknown"}, {"__type": "ST", "Var": "Lamp"}]}
        ids = [str(UUID(int=i)) for i in range(1, 4)]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.smc2"
            with ZipFile(path, "w") as z:
                z.writestr("core.oem", f"""<sysmac><Entity id="{ids[0]}" type="Program" name="Main">
                <ChildEntities><Entity id="{ids[1]}" type="PouBody" name="Part"/>
                <Entity id="{ids[2]}" type="PouBody" name="Other"/></ChildEntities></Entity></sysmac>""")
                z.writestr(ids[1] + ".xml", json.dumps(branch) + json.dumps(simple))
                z.writestr(ids[2] + ".xml", json.dumps(branch) + json.dumps(unknown))

            def query(*args):
                return json.loads(subprocess.check_output([sys.executable, "-B", "-S", str(QUERY),
                                                           str(path), "ladder", *args, "--logic", "--full"]))

            cls.complete = query("Part")
            cls.one = query("Main", "--segment", "1")
            cls.unknown = query("Other", "--segment", "2")

    def setUp(self):
        self.actual = copy.deepcopy(self.complete)
        self.found = verify.segments(self.actual)
        self.reference = verify.template(self.found)
        self.reference["source"] = "sysmac-studio"
        self.first, self.second = self.reference["segments"]
        # Manually specified from the synthetic design, never from graph output.
        self.first.update(inputs=[[3, 1], [2], [], [2], [1, 3]], terminals=[4, 0])
        self.second.update(inputs=[[], [0]], terminals=[1])

    def test_cli_template_has_no_answers_or_names_and_cannot_pass_unchanged(self):
        with TemporaryDirectory() as tmp:
            actual = Path(tmp) / "actual.json"
            ref = Path(tmp) / "reference.json"
            actual.write_text(json.dumps(self.actual), encoding="utf8")

            def invoke(arg, code):
                run = subprocess.run([sys.executable, "-B", "-S", str(CHECKER), str(actual), str(arg)],
                                     capture_output=True)
                self.assertEqual(run.returncode, code)
                self.assertFalse(run.stderr)
                self.assertFalse(any(word in run.stdout for word in (b"Gate", b"Part", b".xml", b"CLs")))
                return json.loads(run.stdout)

            blank = invoke("--template", 0)
            self.assertIsNone(blank["source"])
            self.assertTrue(all(r["inputs"] is r["terminals"] is None for r in blank["segments"]))
            ref.write_text(json.dumps(blank), encoding="utf8")
            self.assertEqual(invoke(ref, 1)["counts"], {"pending": 2})
            ref.write_text(json.dumps(self.reference), encoding="utf-8-sig")
            self.assertEqual(invoke(ref, 0)["counts"], {"matched": 2})
            ref.write_text('{"source":"Gate","source":"Part"}', encoding="utf8")
            self.assertEqual(invoke(ref, 2)["status"], "invalid")

    def test_reordered_nodes_rows_and_distinct_members_with_identical_data(self):
        self.actual["matches"][0]["logic"]["network"]["nodes"].reverse()
        self.reference["segments"].reverse()
        report = verify.compare(verify.segments(self.actual), self.reference)
        self.assertEqual(report["status"], "matched")
        self.assertEqual(report["details"][0]["reference"], 2)
        entries = verify.template(verify.segments(self.one))["segments"]
        self.assertEqual([row["segment"] for row in entries], [1, 1])
        self.assertEqual(entries[0]["data_sha256"], entries[1]["data_sha256"])
        self.assertNotEqual(entries[0]["member_sha256"], entries[1]["member_sha256"])

    def test_differences_and_stale_source_are_separate(self):
        self.first["inputs"][0] = [3]
        self.first["terminals"] = [0]
        self.actual["matches"][1]["data"]["CMT"] = "different source"
        report = verify.compare(verify.segments(self.actual), self.reference)
        self.assertEqual(report["counts"], {"mismatch": 1, "stale": 1})
        self.assertEqual(report["details"][0]["inputs_differ"], [0])
        self.assertTrue(report["details"][0]["terminals_differ"])

    def test_missing_extra_and_unsupported_are_not_successes(self):
        self.first["member_sha256"] = "a" * 64
        report = verify.compare(self.found, self.reference)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["counts"], {"matched": 1, "missing": 1, "extra": 1})
        found = verify.segments(self.unknown)
        ref = verify.template(found)
        ref["source"] = "sysmac-studio"
        ref["segments"][0].update(inputs=[[], [0]], terminals=[1])
        self.assertEqual(verify.compare(found, ref)["counts"], {"unverified": 1})

    def test_partial_exports_and_duplicate_or_missing_nodes_rejected(self):
        for mutation in ("status", "truncated", "has_more", "duplicate", "missing", "field", "record_count",
                         "missing_member", "nonzero_offset"):
            with self.subTest(mutation=mutation), self.assertRaises(verify.Invalid):
                actual = copy.deepcopy(self.actual)
                first = actual["matches"][0]
                nodes = first["logic"]["network"]["nodes"]
                if mutation == "status":
                    actual["status"] = "partial"
                elif mutation == "truncated":
                    first["data_truncated"] = True
                elif mutation == "has_more":
                    actual["coverage"]["has_more"] = True
                elif mutation == "missing_member":
                    actual["coverage"]["target_entities"] += 1
                elif mutation == "nonzero_offset":
                    actual["query"]["offset"] = 1
                elif mutation == "duplicate":
                    actual["matches"][1] = first
                elif mutation == "missing":
                    nodes.pop()
                elif mutation == "field":
                    nodes[1]["field"] = nodes[0]["field"]
                else:
                    actual["evidence"][0]["records"] = 1
                verify.segments(actual)

    def test_bad_indexes_ambiguous_references_and_missing_source_rejected(self):
        for invalid in ([True], [2], [0, 0], [1], [-1], ["0"]):
            with self.subTest(invalid=invalid), self.assertRaises(verify.Invalid):
                self.second["inputs"][1] = invalid
                verify.compare(self.found, self.reference)
        self.second["inputs"][1] = [0]
        self.second["inputs"][0] = [1]
        with self.assertRaises(verify.Invalid):
            verify.compare(self.found, self.reference)
        self.second["inputs"][0] = []
        with self.assertRaises(verify.Invalid):
            verify.compare(self.found, dict(self.reference, segments=[self.first, self.first]))
        with self.assertRaises(verify.Invalid):
            verify.compare(self.found, dict(self.reference, source=None))
