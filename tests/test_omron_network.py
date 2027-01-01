"""Synthetic ladder networks: candidate connectivity must not imply execution."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/plc-omron-code-locator/scripts"))

from smc2_logic import analyze_segment


def flow(arg):
    return {"__type": "PF", "Arg": arg}


def param(arg, value, index, dtype="ANY"):
    return {"__type": "PRM", "Arg": arg, "Var": value, "Type": dtype, "Ix": index}


def chain():
    # Source array order differs from physical order: comparison -> TON -> MOVE.
    compare = {"__type": "F", "Name": "=", "PL": True, "Ix": 6,
               "In": [flow("EN"), param("In1", "Step", 0), param("In2", "INT#2", 1)],
               "Out": [flow("")]}
    timer = {"__type": "FB", "Name": "TON", "Var": "Delay", "Ix": 7, "X": 1,
             "In": [flow("In"), param("PT", "T#2s", 2, "TIME")],
             "Out": [flow("Q"), param("ET", "", 3, "TIME")]}
    move = {"__type": "F", "Name": "MOVE", "Ix": 8, "X": 2,
            "In": [flow("EN"), param("In", "Next", 4)],
            "Out": [flow("ENO"), param("Out", "Step", 5)]}
    del compare["In"][1]["Ix"]  # The zero index is omitted by this layout.
    return {"CLs": [move, compare, timer], "VLs": [], "LRI": 9, "RRI": 10}


def compact_branch():
    return {"CLs": [{"__type": "LD", "Var": "Ready"},
                    {"__type": "ST", "Var": "Start", "X": 1, "Ix": 1, "S": True},
                    {"__type": "ST", "Var": "Stop", "X": 1, "Y": 1, "Ix": 2, "RS": True},
                    {"__type": "ST", "Var": "Lamp", "X": 1, "Y": 2, "Ix": 3}],
            "VLs": [{"X": 1, "Ix": 6}, {"X": 1, "Y": 1, "Ix": 6}], "LRI": 4, "RRI": 5}


class NetworkTests(unittest.TestCase):
    def inspect(self, source, expected="candidate"):
        original = deepcopy(source)
        result = analyze_segment(source)
        self.assertEqual(source, original)
        self.assertEqual(result["topology"], "unverified")
        network = result["network"]
        self.assertEqual(network["status"], expected, network.get("reason"))
        if expected == "unverified":
            self.assertTrue(network["reason"])
            self.assertNotIn("nodes", network)
            self.assertNotIn("edges", network)
            self.assertIsNone(result["expression"])
            return
        self.assertTrue(network["assumptions"])
        cells = source["CLs"]
        fields = [f"CLs[{i}]" for i in range(len(cells))]
        self.assertCountEqual([n["field"] for n in network["nodes"]], fields)
        self.assertCountEqual([e["field"] for e in network["edges"]],
                              fields + [f"VLs[{i}]" for i in range(len(source.get("VLs", [])))])
        return network, {n["field"]: n for n in network["nodes"]}

    def test_parallel_split_merge_and_shared_outputs_keep_their_direct_parents(self):
        row = {"CLs": [{"__type": "ST", "Var": "Y", "X": 2, "Y": 0},
                       {"__type": "LD", "Var": "B", "X": 1, "Y": 0, "Not": True},
                       {"__type": "LD", "Var": "A", "X": 0, "Y": 0},
                       {"__type": "LD", "Var": "C", "X": 1, "Y": 1},
                       {"__type": "ST", "Var": "Z", "X": 2, "Y": 1}],
               "VLs": [{"X": 1, "Y": 0}, {"X": 2, "Y": 0}]}
        network, nodes = self.inspect(row)
        self.assertEqual(network["missing_coordinates"], [])
        self.assertCountEqual(network["terminals"], ["CLs[0]", "CLs[4]"])
        self.assertEqual(nodes["CLs[2]"]["inputs"], [])
        for field in ("CLs[1]", "CLs[3]"):
            self.assertEqual(nodes[field]["inputs"], ["CLs[2]"])
        for field in network["terminals"]:
            self.assertEqual(nodes[field]["kind"], "coil")
            self.assertCountEqual(nodes[field]["inputs"], ["CLs[1]", "CLs[3]"])
            self.assertTrue(nodes[field]["condition"])
        self.assertEqual(nodes["CLs[0]"]["condition"], nodes["CLs[4]"]["condition"])
        self.assertIn("Y :=", analyze_segment(row)["expression"])

    def test_set_reset_are_not_ordinary_assignments(self):
        row = compact_branch()
        network, nodes = self.inspect(row)
        self.assertIn("CLs[0].X", network["missing_coordinates"])
        self.assertIn("VLs[0].Y", network["missing_coordinates"])
        self.assertCountEqual(network["terminals"], ["CLs[1]", "CLs[2]", "CLs[3]"])
        for i, kind in enumerate(("set", "reset", "coil"), 1):
            node = nodes[f"CLs[{i}]"]
            self.assertEqual(node["kind"], kind)
            self.assertEqual(node["inputs"], ["CLs[0]"])
        expression = analyze_segment(row)["expression"]
        self.assertIn("(* set *) Start := Ready;", expression)
        self.assertIn("(* reset *) Stop := Ready;", expression)

    def test_flow_crossing_a_timer_must_depend_on_q_not_the_timer_input(self):
        row = chain()
        network, nodes = self.inspect(row)
        self.assertEqual(network["terminals"], ["CLs[0]"])
        compare, timer, move = [nodes[f"CLs[{i}]"] for i in (1, 2, 0)]
        self.assertEqual([n["kind"] for n in (compare, timer, move)], ["comparison", "timer", "move"])
        self.assertEqual(compare["predicate"], {"left": "CLs[1].In[1]", "operator": "=",
                                                "right": "CLs[1].In[2]"})
        self.assertEqual([p.get("value") for p in compare["pins"][1:3]], ["Step", "INT#2"])
        self.assertTrue(compare["PL"])
        self.assertEqual(timer["inputs"], [compare["field"]])
        self.assertEqual(move["inputs"], [timer["field"]])
        self.assertIn(timer["flow_out"], move["condition"])
        self.assertNotEqual(timer["condition"], move["condition"])
        self.assertEqual(timer["instance"], "Delay")
        self.assertEqual(timer["flow_out"], "CLs[2].Out[0]")
        pins = {p["field"]: p for p in timer["pins"]}
        self.assertEqual(pins["CLs[2].In[1]"]["value"], "T#2s")
        self.assertEqual(pins["CLs[2].Out[1]"]["value"], "")
        expression = analyze_segment(row)["expression"]
        self.assertIn("candidate call TON instance Delay", expression)
        self.assertIn("semantics unverified", expression)

    def test_explicit_xy_cannot_mask_index_conflicts(self):
        for make in (chain, compact_branch):
            row = make()
            for item in row["CLs"] + row["VLs"]:
                item.setdefault("X", 0)
                item.setdefault("Y", 0)
            self.inspect(row)
            self.inspect(dict(row, RRI=row["RRI"] + 1), "unverified")
            if row["VLs"]:
                row["VLs"][0]["Ix"] += 1
            else:
                row["CLs"][0]["Out"][1]["Ix"] = row["CLs"][1]["Ix"]
            self.inspect(row, "unverified")
        row = {"CLs": [{"__type": "LD", "Var": "A", "X": 0, "Y": 0, "Ix": 1},
                       {"__type": "ST", "Var": "B", "X": 1, "Y": 0, "Ix": 1}]}
        self.inspect(row, "unverified")

    def test_opaque_terminal_block_needs_explicit_flow_and_consistent_io(self):
        contact = {"__type": "LD", "Var": "Go", "X": 0, "Y": 0}
        block = {"__type": "FB", "Name": r"\\Library\Unit", "Var": "UnitA", "UD": True,
                 "X": 1, "Y": 0, "Ix": 4,
                 "In": [flow("Enable"), dict(param("Data", "Buffer", 1), IO=True)],
                 "Out": [flow("Status"), param("Result", "", 2), dict(param("Data", "Buffer", 3), IO=True)]}
        row = {"CLs": [contact, block]}
        graph, nodes = self.inspect(row)
        self.assertEqual(graph["terminals"], ["CLs[1]"])
        self.assertEqual(nodes["CLs[1]"]["inputs"], ["CLs[0]"])
        self.assertEqual(nodes["CLs[1]"]["semantics"], "unverified")
        self.assertTrue(nodes["CLs[1]"]["pins"][1]["io"])
        self.assertIn("candidate call", analyze_segment(row)["expression"])
        for changes in ({"UD": False}, {"Name": r"\\lib\..\bad"},
                        {"In": [flow("Enable"), None]}, {"Out": [*block["Out"], flow("Other")]}):
            self.inspect({"CLs": [contact, dict(block, **changes)]}, "unverified")
        # Plain user-FB form: identifier name, arbitrary flow pins, no IO pair.
        plain = dict(block, Name="FB_Unit", Ix=3, In=[flow("Run"), param("Speed", "SetSpeed", 1)],
                     Out=[flow("Running"), param("Fault", "UnitFault", 2)])
        self.inspect({"CLs": [contact, plain]})
        for changes in ({"Arg": "Result"}, {"IO": 1}, {"Type": "BOOL"}, {"Var": "Other"}, {"Ix": 1}):
            bad = deepcopy(row)
            bad["CLs"][1]["Out"][2].update(changes)
            self.inspect(bad, "unverified")
        # A coil downstream of the block flow output is now a candidate.
        self.inspect({"CLs": [contact, block, {"__type": "ST", "Var": "Y", "X": 2, "Y": 0}]})

    def test_action_with_trailing_horizontal_wire_has_one_terminal(self):
        row = chain()
        row["CLs"].append({"__type": "HL", "X": 3})
        graph, nodes = self.inspect(row)
        self.assertEqual(graph["terminals"], ["CLs[0]"])
        self.assertEqual(nodes["CLs[3]"]["signal"], "@CLs[0].Out[0]")
        # A timer output or comparison alone cannot be treated as a destination.
        row["CLs"] = [{"__type": "LD", "Var": "X", "X": 0, "Y": 0},
                      {"__type": "HL", "X": 1, "Y": 0}]
        self.inspect({"CLs": row["CLs"]}, "unverified")

    def test_trigger_and_arithmetic_keep_q_eno_and_result_separate(self):
        edge = {"__type": "FB", "Name": "R_TRIG", "Var": "Pulse", "X": 1, "Y": 0,
                "In": [flow("Clk")], "Out": [flow("Q")]}
        add = {"__type": "F", "Name": "ADD", "X": 2, "Y": 0, "PL": True,
               "In": [flow("EN"), param("In1", "Counter", 0), param("In2", "1", 1)],
               "Out": [flow("ENO"), param("", "Counter", 2)]}
        contact = {"__type": "LD", "X": 0, "Y": 0, "Var": "Start"}
        coil = {"__type": "ST", "X": 3, "Y": 0, "Var": "Ready"}
        net, nodes = self.inspect({"CLs": [contact, edge, add, coil]})
        self.assertEqual(net["terminals"], ["CLs[3]"])
        self.assertEqual(nodes["CLs[2]"]["condition"], "@CLs[1].Out[0]")
        self.assertEqual(nodes["CLs[3]"]["condition"], "@CLs[2].Out[0]")
        self.assertEqual(nodes["CLs[2]"]["pins"][-1]["value"], "Counter")
        self.assertNotIn("Counter", nodes["CLs[3]"]["condition"])

    def test_missing_coordinates_need_consistent_rail_cell_and_pin_indices(self):
        for bad in ("rail", "pin", "cell", "unindexed", "gap", "bad_pin"):
            with self.subTest(bad=bad):
                row = chain()
                move, compare, timer = row["CLs"]
                if bad == "rail":
                    del row["RRI"]
                elif bad == "pin":
                    timer["In"][1]["Ix"] = move["Ix"]
                elif bad == "cell":
                    move["Ix"] = compare["Ix"]
                elif bad == "unindexed":
                    del move["Out"][1]["Ix"]
                elif bad == "gap":
                    move["X"] = 3
                else:
                    timer["Out"][0]["Arg"] = "ENO"
                self.inspect(row, "unverified")

    def test_damaged_junction_or_coil_cannot_be_silently_discarded(self):
        for bad in ("dangling", "duplicate", "index_gap", "split_run", "dual", "not_bool"):
            with self.subTest(bad=bad):
                row = compact_branch()
                if bad == "dangling":
                    row["VLs"].append({"X": 1, "Y": 2, "Ix": 6})
                elif bad == "duplicate":
                    row["VLs"].append(dict(row["VLs"][1]))
                elif bad == "index_gap":
                    for v in row["VLs"]:
                        v["Ix"] = 7
                elif bad == "split_run":
                    row["VLs"][1]["Ix"] = 7
                elif bad == "dual":
                    row["CLs"][1]["RS"] = True
                else:
                    row["CLs"][1]["S"] = 1
                self.inspect(row, "unverified")
