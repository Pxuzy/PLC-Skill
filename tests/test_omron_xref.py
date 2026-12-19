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
from smc2_xref import ladder_context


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

    def ladder_hits(self, segment, *flags):
        self.data[f"s/{uid(4)}.xml"] = json.dumps(segment)
        out = self.run_xref("--scope", "Main", *flags, term="Needle")
        self.assertEqual(out["coverage"]["binding"], "unverified")
        return [m["data"] for m in out["references"]["matches"]]

    def test_literal_path_does_not_borrow_contact_context(self):
        literal, = self.ladder_hits({"CLs": [{"__type": "LD", "Var": "Other"}],
                                    "CLs[0].Var": "Needle"}, "--full")
        self.assertEqual(literal["occurrences"][0]["role"], "field")
        self.assertNotIn("context", literal)
        self.assertEqual(literal["field_path"], ["CLs[0].Var"])
        self.assertEqual(literal["field"], '["CLs[0].Var"]')

    def test_real_coil_and_literal_key_have_distinct_locations(self):
        coil, literal = self.ladder_hits({"CLs": [{"__type": "ST", "Var": "Needle"}],
                                         "CLs[0].Var": "Needle"})
        self.assertNotEqual(coil["location"], literal["location"])
        self.assertEqual(coil["field"], "CLs[0].Var")
        self.assertEqual(coil["field_path"], ["CLs", 0, "Var"])
        self.assertEqual(coil["occurrences"][0]["role"], "coil")
        self.assertEqual(literal["occurrences"][0]["role"], "field")

    def test_literal_pin_keys_do_not_inherit_direction_or_instance(self):
        segment = {"CLs": [{"__type": "FB", "Name": "Timer", "Var": "Instance",
                            "Out": [{"Arg": "Q", "Var": "Needle"}],
                            "Out[0].Var": "Needle", "Out[0]": {"Var": "Needle"}}],
                   "CLs[0].Out[0].Var": "Needle"}
        pin, *literals = self.ladder_hits(segment)
        self.assertEqual(pin["field_path"], ["CLs", 0, "Out", 0, "Var"])
        self.assertEqual(pin["occurrences"][0]["role"], "output_pin")
        self.assertEqual(len({row["location"] for row in [pin, *literals]}), 4)
        for row in literals:
            self.assertNotIn("context", row)
            self.assertEqual(row["occurrences"][0]["role"], "field")

    def test_string_zero_in_pin_object_is_not_an_array_index(self):
        fake, real = self.ladder_hits({"CLs": [
            {"__type": "FB", "In": {"0": {"Var": "Needle"}}},
            {"__type": "F", "In": [{"Var": "Needle"}]}]})
        self.assertEqual(fake["field_path"], ["CLs", 0, "In", "0", "Var"])
        self.assertEqual(fake["occurrences"][0]["role"], "field")
        self.assertEqual(real["field_path"], ["CLs", 1, "In", 0, "Var"])
        self.assertEqual(real["occurrences"][0]["role"], "input_pin")

    def test_context_only_accepts_real_nonnegative_indices(self):
        segment = {"CLs": [{"__type": "FB", "Var": "Timer", "In": [{"Var": "Needle"}]}]}
        self.assertEqual(ladder_context(segment, ("CLs", 0, "Var"))["element"], "FB")
        self.assertEqual(ladder_context(segment, ["CLs", 0, "In", 0, "Var"])["direction"], "In")
        for index in ("0", False, -1, 0.0, 1):
            with self.subTest(index=index):
                self.assertFalse(ladder_context(segment, ["CLs", index, "Var"]))
                self.assertFalse(ladder_context(segment, ["CLs", 0, "In", index, "Var"]))
        self.assertFalse(ladder_context(segment, "CLs[0].Var"))

    def test_special_key_locations_round_trip_without_flattening(self):
        segment = {"CLs": [], "a.b": "Needle", "a": {"b": "Needle"},
                   "a[0]": "Needle", "quoted\".\n[0]\\": {"": "Needle"}}
        hits = self.ladder_hits(segment)
        self.assertEqual(len({row["location"] for row in hits}), 4)
        for row in hits:
            value = segment
            for part in row["field_path"]:
                value = value[part]
            self.assertEqual(value, row["text"])
            self.assertNotIn("\n", row["location"])

    def test_only_top_level_cmt_counts_as_segment_comment(self):
        rows = self.ladder_hits({"CLs": [], "CMT": "Needle", "": {"CMT": "Needle"}})
        self.assertEqual([r["occurrences"][0]["role"] for r in rows], ["comment", "field"])

    def test_clipped_hit_keeps_its_structural_path(self):
        row, = self.ladder_hits({"CLs": [{"__type": "LD", "Var": "Needle"}]}, "--chars", "2")
        self.assertTrue(row["truncated"])
        self.assertEqual(row["field_path"], ["CLs", 0, "Var"])
        self.assertEqual(row["occurrences"][0]["role"], "field")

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
