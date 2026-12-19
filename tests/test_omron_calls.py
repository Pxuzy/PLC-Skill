"""Only recognize specific ladder call signatures, never inferred parameter values."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/plc-omron-code-locator/scripts"))

from smc2_calls import describe_call


def pf(arg):
    return {"__type": "PF", "Arg": arg}


def prm(arg, value, dtype="ANY", **extra):
    return {"__type": "PRM", "Arg": arg, "Var": value, "Type": dtype, **extra}


def move():
    return {"__type": "F", "Name": "MOVE", "Ix": 2,
            "In": [pf("EN"), prm("In", "INT#1")],
            "Out": [pf("ENO"), prm("Out", "Buffer[1]", Ix=1)]}


def timer():
    return {"__type": "FB", "Name": "TON", "Var": "Unit[2].Delay",
            "In": [pf("In"), prm("PT", "T#3s", "TIME")],
            "Out": [pf("Q"), prm("ET", "", "TIME")]}


class CallTests(unittest.TestCase):
    def rejected(self, cell):
        with self.assertRaises(ValueError) as error:
            describe_call(cell, "CLs[1]")
        self.assertTrue(str(error.exception))
        self.assertNotIn("NotToEcho", str(error.exception))

    def check(self, cell, kind):
        original = deepcopy(cell)
        call = describe_call(cell, "CLs[7]")
        self.assertEqual(cell, original)
        self.assertEqual(call["field"], "CLs[7]")
        self.assertEqual((call["name"], call["kind"]), (cell["Name"], kind))
        self.assertEqual(call["flow_in"], "CLs[7].In[0]")
        self.assertEqual(call["flow_out"], "CLs[7].Out[0]")
        expected = [(d, i, p) for d in ("In", "Out") for i, p in enumerate(cell[d])]
        self.assertEqual(len(call["pins"]), len(expected))
        for hit, (direction, index, pin) in zip(call["pins"], expected):
            self.assertEqual(hit["field"], f"CLs[7].{direction}[{index}]")
            self.assertEqual(hit["direction"], direction)
            self.assertEqual((hit["type"], hit["arg"]), (pin["__type"], pin["Arg"]))
            if "Var" in pin:
                self.assertEqual(hit["value"], pin["Var"])
            else:
                self.assertNotIn("value", hit)
        self.assertNotIn("expression", call)
        return call

    def test_comparison_output_is_a_flow_pin_with_empty_name(self):
        for op in ("=", "<>", "<=", ">", ">=", "<"):
            self.check({"__type": "F", "Name": op, "PL": True, "In": [pf("EN"),
                        prm("In1", "INT#1", "ANY_ELEMENTARY, ENUM"), prm("In2", "Mode", "INT")],
                        "Out": [pf("")]}, "comparison")

    def test_move_and_arithmetic_preserve_unnamed_parameter_and_flow_separately(self):
        self.assertNotIn("instance", self.check(move(), "move"))
        for name in ("ADD", "SUB"):
            self.check({"__type": "F", "Name": name,
                        "In": [pf("EN"), prm("In1", "N", "ANY_NUM"), prm("In2", "INT#1", "ANY_NUM")],
                        "Out": [pf("ENO"), prm("", "N", "ANY_NUM")]}, "arithmetic")

    def test_conversions_require_both_declared_types_and_unnamed_result(self):
        for source, dest in (("WORD", "INT"), ("WORD", "REAL"), ("REAL", "WORD"), ("INT", "WORD")):
            call = {"__type": "F", "Name": source + "_TO_" + dest,
                    "In": [pf("EN"), prm("In", "Input", source)],
                    "Out": [pf("ENO"), prm("", "Destination", dest)]}
            self.check(call, "conversion")
            self.rejected(dict(call, Name="ANY_TO_" + dest))
            self.rejected(dict(call, Out=[pf("ENO"), prm("", "Destination", source)]))
            self.rejected(dict(call, In=[pf("EN"), prm("In", "Input", dest)]))

    def test_stateful_block_exposes_instance_and_empty_et_without_simulation(self):
        for name in ("TON", "TOF", "TP"):
            call = self.check(dict(timer(), Name=name), "timer")
            self.assertEqual(call["instance"], "Unit[2].Delay")
            self.assertEqual(call["pins"][-1]["value"], "")
        for name in ("R_TRIG", "F_TRIG"):
            self.check({"__type": "FB", "Name": name, "Var": "Edge1",
                        "In": [pf("Clk")], "Out": [pf("Q")]}, "edge")

    def test_unsupported_and_malformed_calls_do_not_throw_type_errors(self):
        for cell in (None, "F", [], {}, dict(move(), Name=[]), dict(move(), Name="NotToEcho"),
                     dict(move(), __type="FB"), dict(move(), __type={}), dict(move(), Var="extra"),
                     dict(move(), PL=1), dict(move(), Ix=False), dict(move(), Not=True),
                     dict(timer(), Name="R_TRIG"), dict(timer(), Var=""), dict(timer(), Var=[]),
                     dict(timer(), Var="x := NotToEcho;"), dict(timer(), PL=True)):
            self.rejected(cell)

    def test_no_fallback_for_wrong_pin_kinds_order_counts_or_extensions(self):
        for inputs in (None, {}, "In", [], [pf("EN")], move()["In"] * 2, list(reversed(move()["In"])),
                       [pf("IN"), prm("In", "x")], [pf("EN"), pf("In")],
                       [pf("EN"), None], [dict(pf("EN"), Var="Enable"), prm("In", "x")],
                       [prm("EN", "Enable"), prm("In", "x")]):
            self.rejected(dict(move(), In=inputs))
        for change in ({"Arg": []}, {"Arg": "NotToEcho"}, {"Var": {}}, {"Var": "x" * 1025},
                       {"Var": " "}, {"Var": "x\nNotToEcho"}, {"IO": True}, {"IO": 1},
                       {"Ix": True}, {"Ix": -1}, {"Ix": 1_000_000}, {"Type": []},
                       {"Type": ""}, {"Unknown": "NotToEcho"}):
            cell = move()
            cell["In"][1].update(change)
            self.rejected(cell)
        self.rejected(dict(move(), Out=[pf("ENO"), prm("Out", "")]))
        self.rejected(dict(timer(), Out=[pf("Q"), prm("ET", "Elapsed", "BOOL")]))
