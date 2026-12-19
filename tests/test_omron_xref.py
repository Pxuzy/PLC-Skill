"""Cross-reference CLI checks using only synthetic archives."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_omron_query import SCRIPT, fixture, uid

sys.path.insert(0, str(SCRIPT.parent))
from smc2_query import Query, arguments


class XrefTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "offline.smc2"
        self.data = fixture()

    def run_xref(self, *flags, term="xSample"):
        with ZipFile(self.archive, "w") as archive:
            for name, data in self.data.items():
                archive.writestr(name, data)
        argv = [str(self.archive), "xref", term, *flags]
        out = Query(arguments(argv)).run()
        self.assertNotIn(self.archive.name, json.dumps(out))
        return out

    def test_scoped_hits_include_independent_declarations_and_references(self):
        out = self.run_xref("--scope", "Main", term="XSAMPLE")
        self.assertEqual(out["status"], "complete")
        self.assertEqual(out["coverage"]["opened"], 4)
        self.assertTrue(out["coverage"]["search_complete"])
        decl, = out["declarations"]["matches"]
        self.assertEqual(decl["data"]["N"], "xSample")
        self.assertEqual(decl["data"]["matched_fields"], ["N"])
        rows = [m["data"] for m in out["references"]["matches"]]
        self.assertEqual([d["occurrences"][0]["role"] for d in rows],
                         ["code", "contact", "code", "input_pin"])
        self.assertEqual(rows[-1]["context"]["name"], "Demo")
        self.assertEqual(rows[-1]["context"]["pin"], "IN")

    def test_assignment_is_not_a_named_argument_comment_or_string(self):
        self.data[f"s/{uid(3)}.xml"] = (
            "<StructuredTextModel><Text>"
            "xSample := xSample; fb(xSample := 'xSample'); // xSample\n"
            "(* xSample *)\n"
            "rack.xSample := FALSE;\n"
            "xSample2 := xSample12;\n"
            "</Text></StructuredTextModel>")
        rows = [m["data"] for m in self.run_xref("--scope", "Main")["references"]["matches"]
                if m["format"] == "st"]
        self.assertEqual([[o["role"] for o in d["occurrences"]] for d in rows],
                         [["assignment_candidate", "code", "code", "string", "comment"],
                          ["comment"], ["code"]])

    def test_contacts_coils_instances_pins_and_labels_are_distinct(self):
        self.data[f"s/{uid(4)}.xml"] = json.dumps({
            "CLs": [{"__type": "LD", "Var": "xSample[0]", "Not": True},
                    {"__type": "ST", "Var": "xSample", "S": True},
                    {"__type": "FB", "Var": "xSample", "Name": "Timer",
                     "In": [{"Var": "xSample", "Arg": "xSample", "IO": True}],
                     "Out": [{"Var": "xSample", "Arg": "Q"}]},
                    {"__type": "IST", "TXT": "xSample := 1; // xSample"}],
            "CMT": "xSample"})
        rows = [m["data"] for m in self.run_xref("--scope", "Main")["references"]["matches"]
                if m["format"] == "ladder"]
        self.assertEqual([p["role"] for d in rows for p in d["occurrences"]],
                         ["contact", "coil", "instance", "inout_pin", "field",
                          "output_pin", "assignment_candidate", "comment", "comment"])
        self.assertEqual(rows[5]["context"]["instance"], "xSample")

    def test_missing_scope_and_unread_sources_never_prove_absence(self):
        absent = self.run_xref("--scope", "no_such_scope")
        self.assertEqual(absent["status"], "not_found")
        self.assertFalse(absent["coverage"]["search_complete"])
        for flags in [("--all",), ("--all", "--full")]:
            out = self.run_xref(*flags, term="no_such_var")
            self.assertEqual(out["status"], "partial")
            self.assertFalse(out["coverage"]["search_complete"])
            self.assertEqual(out["references"]["coverage"]["issues"]["encrypted"], 1)
        clear = self.run_xref("--scope", "Main", term="no_such_var")
        self.assertEqual(clear["status"], "not_found")
        self.assertTrue(clear["coverage"]["search_complete"])

    def test_subqueries_keep_their_own_paging_and_clipping(self):
        page = self.run_xref("--scope", "Main", "--limit", "1", "--chars", "1")
        self.assertEqual(page["status"], "partial")
        self.assertTrue(page["coverage"]["truncated"])
        self.assertIsNone(page["declarations"]["coverage"]["next_offset"])
        self.assertEqual(page["references"]["coverage"]["next_offset"], 1)
        self.assertEqual(page["references"]["matches"][0]["data"]["occurrences"][0]["role"], "code")
        full = self.run_xref("--scope", "Main", "--full")
        self.assertEqual(full["status"], "complete")
        self.assertFalse(full["coverage"]["truncated"])
        self.assertEqual(len(full["references"]["matches"]), 4)

    def test_index_not_promoted_to_coil_and_file_names_are_private(self):
        self.data[f"s/{uid(4)}.xml"] = json.dumps({
            "CLs": [{"__type": "ST", "Var": "Out[xSample]"},
                    {"__type": "FB", "Name": "T" * 500, "Var": "Demo",
                     "Out": [{"Var": "xSample", "Arg": "Q"}]}]})
        result = self.run_xref("--scope", "Main", "--export", "local-only.json")
        self.assertNotIn("local-only.json", json.dumps(result))
        index, pin = [m["data"] for m in result["references"]["matches"] if m["format"] == "ladder"]
        self.assertEqual(index["occurrences"][0]["role"], "field")
        self.assertTrue(pin["context"]["omitted"])
        self.assertNotIn("name", pin["context"])
