"""Synthetic ladder candidates: source records are evidence, geometry is conditional."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "plc-omron-code-locator" / "scripts"))

from smc2_logic import analyze_segment


def contact(var, x, y=0, **extra):
    return {"__type": "LD", "Var": var, "X": x, "Y": y, **extra}


def coil(x, **extra):
    return {"__type": "ST", "Var": "Out", "X": x, "Y": 0, **extra}


class LogicTests(unittest.TestCase):
    def rejected(self, row):
        result = analyze_segment(row)
        self.assertEqual(result["status"], "unverified")
        self.assertIsNone(result["expression"])
        self.assertTrue(result["reason"])
        self.assertNotIn("edges", result)

    def test_compact_preserves_missing_coordinates_and_marks_all_assumptions(self):
        for count in (1, 2, 3):
            cells = [{"__type": "LD", "Var": "Start[0]"}]
            cells += [{"__type": "LD", "Var": f"Start[{y}]", "Y": y} for y in range(1, count)]
            cells.append({"__type": "ST", "Var": "Run", "X": 1})
            lines = [{"X": 1, **({"Y": y} if y else {})} for y in range(count - 1)]
            row = {"CLs": cells, "VLs": lines, "LRI": len(cells), "RRI": len(cells) + 1}
            original = deepcopy(row)
            result = analyze_segment(row)
            self.assertEqual(result["status"], "candidate")
            self.assertEqual(result["topology"], "unverified")
            self.assertEqual(result["expression"].count(" OR "), count - 1)
            self.assertIn("CLs[0].Y", result["missing_coordinates"])
            self.assertEqual(len(result["edges"]), count * 2)
            self.assertTrue(result["assumptions"])
            self.assertEqual(row, original)
            self.rejected(dict(row, RRI=20))
            if lines:
                self.rejected(dict(row, VLs=[]))

    def test_series_parallel_negation_and_wire_follow_geometry_not_array_order(self):
        row = {"CLs": [coil(2), contact("B", 1, Not=True), contact("C", 0, 1),
                       {"__type": "HL", "X": 1, "Y": 1}, contact("A", 0)],
               "VLs": [{"X": 2, "Y": 0}]}
        result = analyze_segment(row)
        self.assertEqual(result["expression"], "Out := ((A AND NOT B) OR C);")
        self.assertEqual(result["missing_coordinates"], [])
        self.assertEqual(result["edges"][-1], {"field": "VLs[0]", "from": [2, 0], "to": [2, 1]})
        self.rejected(dict(row, VLs=[]))

    def test_split_merge_and_floating_branches(self):
        row = {"CLs": [contact("A", 0), contact("B", 1), contact("C", 1, 1), coil(2)],
               "VLs": [{"X": 1, "Y": 0}, {"X": 2, "Y": 0}]}
        self.assertEqual(analyze_segment(row)["expression"], "Out := ((A AND B) OR (A AND C));")
        for lines in (row["VLs"][:1], row["VLs"][1:], row["VLs"] * 2,
                      row["VLs"] + [{"X": 1, "Y": 1}]):
            self.rejected(dict(row, VLs=lines))

    def test_unknown_semantics_conflicting_shape_and_invalid_values(self):
        for first in [contact("A", 0, Not=1), contact("A", 0, Edge=True),
                      contact("A OR B", 0), contact("A", True), contact("A", -1),
                      contact("A", 0, 10**16), {"__type": "LD", "Var": "A"},
                      {"__type": "FB"}, {"__type": []}, {"__type": "HL", "X": 0, "Y": 0}]:
            self.rejected({"CLs": [first, coil(1)]})
        for tail in [[coil(2)], [contact("B", 0), coil(1)]]:
            self.rejected({"CLs": [contact("A", 0), *tail]})
        # Set/reset and multi-coil rungs now yield labelled candidates.
        for tail, marker in [([coil(1, S=True)], "(* set *)"), ([coil(1, RS=True)], "(* reset *)"),
                             ([coil(1), {"__type": "ST", "Var": "Out2", "X": 1, "Y": 1, "Ix": 2}], "Out :=")]:
            result = analyze_segment({"CLs": [contact("A", 0), *tail],
                                      "VLs": [{"X": 1, "Y": 0}] if len(tail) > 1 else []})
            self.assertEqual(result["status"], "candidate", result)
            self.assertIn(marker, result["expression"])
        self.rejected({"CLs": [contact("A", 0), coil(1)], "disabled": True})

    def test_plain_user_fb_and_inline_st_yield_labelled_candidates(self):
        block = {"__type": "FB", "Name": "FB_Demo", "Var": "DemoA", "UD": True, "Ix": 3,
                 "In": [{"__type": "PF", "Arg": "RunEnable"},
                        {"__type": "PRM", "Arg": "Speed", "Type": "INT", "Var": "SetSpeed", "Ix": 1}],
                 "Out": [{"__type": "PF", "Arg": "Running"},
                         {"__type": "PRM", "Arg": "Fault", "Type": "BOOL", "Var": "DemoFault", "Ix": 2}]}
        row = {"CLs": [block, {"__type": "ST", "Var": "MotorOn", "X": 1}],
               "VLs": [], "LRI": 4, "RRI": 5}
        result = analyze_segment(row)
        self.assertEqual(result["status"], "candidate", result)
        self.assertIn("candidate call FB_Demo instance DemoA", result["expression"])
        self.assertIn("Speed:=SetSpeed", result["expression"])
        self.assertIn("Fault=>DemoFault", result["expression"])
        self.assertIn("semantics unverified", result["expression"])
        self.assertIn("MotorOn := @CLs[0].Out[0];", result["expression"])
        inline = {"CLs": [contact("First", 0),
                          {"__type": "IST", "TXT": "A := 1;\nB := 2;", "X": 1, "Ix": 1}],
                  "VLs": [], "LRI": 2, "RRI": 3}
        result = analyze_segment(inline)
        self.assertEqual(result["status"], "candidate", result)
        self.assertIn("inline ST at CLs[1]: 2 lines", result["expression"])
        self.assertNotIn("A := 1", result["expression"])
        self.rejected({"CLs": [{"__type": "IST", "TXT": 3, "X": 0}]})

    def test_size_limits_bound_exponential_branch_expansion(self):
        row = {"CLs": [contact("A", x) for x in range(81)] + [coil(81)]}
        self.rejected(row)
        cells = [contact("A", x, y) for x in range(12) for y in range(2)]
        lines = [{"X": x, "Y": 0} for x in range(1, 13)]
        self.rejected({"CLs": cells + [coil(12)], "VLs": lines})


if __name__ == "__main__":
    unittest.main()
