"""Optional, offline checks for the pinned projects in tests/fixtures/omron/README.md."""

import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/plc-omron-code-locator/scripts/smc2_query.py"
SAMPLES = ROOT / "tests/fixtures/omron/work"


class PublicProjectTests(unittest.TestCase):
    def check_pair(self, name, digest, device, model, *, programs, blocks, tasks, bodies, tables,
                   queries, protected=0):
        original = SAMPLES / name
        if not original.parent.exists():
            self.skipTest("Optional project not installed: " + original.stem)
        copy = original.with_suffix(".zip")
        self.assertTrue((original.parent / "LICENSE").is_file(), "Keep the project license with the pair")
        for path in (original, copy):
            self.assertTrue(path.is_file(), "Incomplete sample pair: " + path.name)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, path.name)
        with ZipFile(copy) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            self.assertFalse(any(n.lower().endswith(".smc2") for n in names))
            oem, = [n for n in names if n.endswith(".oem")]
            self.assertEqual(oem, f"{Path(oem).stem}/{Path(oem).stem}.oem")

        jobs = {
            "index": ("list", "complete", 0),
            "programs": ("find --type Program", "complete", programs),
            "blocks": ("find --type FunctionBlock", "complete", blocks),
            "tasks": ("find --type NexTask", "complete", tasks),
            "model": (f"get {device} --ext xml --field ModelName", "complete", 1),
            "bodies": ("text __NoResultExpected_lab_9476__ --all", "partial" if protected else "not_found", 0),
            "tables": ("var __NoResultExpected_lab_9476__ --all", "not_found", 0),
        }
        jobs.update(queries)
        payload = json.dumps([cmd.split() for cmd, _, _ in jobs.values()]).encode()
        partial = any(status in ("ambiguous", "partial") for _, status, _ in jobs.values())

        def batch(path):
            result = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
                                     str(path), "batch"], input=payload, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 2 if partial else 0)
            self.assertFalse(result.stderr, "Unexpected CLI diagnostics")
            output = json.loads(result.stdout)
            self.assertEqual(output["status"], "partial" if partial else "complete")
            self.assertIsNone(output["coverage"]["next_request"])
            self.assertEqual(len(output["results"]), len(jobs))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
            return output

        first, second = batch(original), batch(copy)
        # Do not dump project content or configuration on a mismatch.
        self.assertTrue(first == second, "SMC2 and ZIP responses differ")
        results = dict(zip(jobs, first["results"]))
        for key, (_, status, count) in jobs.items():
            result = results[key]
            self.assertEqual(result["status"], status, key)
            self.assertEqual(result["coverage"]["total_matches"], count, key)
        self.assertEqual(results["index"]["location"], oem)
        self.assertEqual(results["model"]["matches"][0]["data"]["text"], model)
        text = results["bodies"]["coverage"]
        self.assertEqual((text["target_entities"], text["searched_targets"], text["unread_targets"]),
                         (bodies, bodies - protected, protected))
        self.assertEqual(text["issues"], {"encrypted": protected} if protected else {})
        self.assertEqual(text["search_complete"], not protected)
        variables = results["tables"]["coverage"]
        self.assertTrue(variables["search_complete"])
        self.assertEqual(variables["target_entities"], tables)
        return {key: result["matches"] for key, result in results.items()}

    def test_factory(self):
        rows = self.check_pair(
            "01-Factory/ProjetoFinal.smc2",
            "4db58964a11e697c97aa3b95b4c3f8dca34e8305c304c0fff1fe1f94308e0ee6",
            "5e18bb1f", "NX1P2", programs=1, blocks=10, tasks=1, bodies=33, tables=14,
            queries={
                "name": ("find Program0", "ambiguous", 2),
                "rungs": ("get Program0 --type Program --part body --limit 500 --chars 50000", "complete", 487),
                "step": ("ladder Main_Etapas --segment 2", "complete", 1),
                "ton_text": ("text TON --whole-word --all --limit 100", "complete", 44),
                "ton_var": ("var TON --whole-word --all --limit 100", "complete", 59),
                "block": ("get NodeDatRead --part both --chars 100000", "complete", 21),
                "inputs": ("get Input_Dig --type PouBody --limit 1", "partial", 60),
                "outputs": ("get Output_Dig --type PouBody --limit 1", "partial", 96),
                "start": ("var Botao_START --all --name-only", "complete", 2),
                "uses": ("text Botao_START --all --whole-word", "complete", 5),
                "digital": ("ladder Input_Dig --segment 1", "complete", 1),
                "physical": ("ladder Input_Fisico --segment 1", "complete", 1),
                "timer": ("var Teste --all --name-only", "complete", 1),
                "mentions": ("text Teste --all --whole-word", "complete", 2),
                "call": ("ladder Main_Etapas --segment 1 --chars 100000", "complete", 1),
            })
        self.assertEqual({m["type"] for m in rows["name"]}, {"Program", "NexAssociatedProgram"})
        self.assertEqual(len({m["member"] for m in rows["rungs"]}), 21)
        self.assertEqual(len(rows["rungs"]), 487)
        self.assertEqual({m["format"] for m in rows["block"]}, {"slwd", "st"})
        self.assertEqual({(m["location"], m["data"]["group"]) for m in rows["start"]},
                         {("L170", "VAR_EXTERNAL"), ("L14", "VAR_GLOBAL")})
        self.assertCountEqual([(m["identity"]["name"], m["location"].split()[0]) for m in rows["uses"]],
                              [("Main_Etapas", "segment[1]"), ("Main_Etapas", "segment[2]"),
                               ("Main_Etapas", "segment[11]"), ("Input_Fisico", "segment[1]"),
                               ("Input_Dig", "segment[1]")])
        for key, source in (("digital", "in_dig[0]"), ("physical", "IN_BIT_01")):
            self.assertEqual([c["Var"] for c in rows[key][0]["data"]["CLs"]], [source, "Botao_START"])
        self.assertEqual(rows["timer"][0]["data"]["D"], "TON")
        self.assertCountEqual([m["data"]["field"] for m in rows["mentions"]], ["CLs[1].Var", "CMT"])
        call = rows["call"][0]["data"]["CLs"][1]
        self.assertEqual((call["Name"], call["Var"]), ("TON", "Teste"))

    def test_multiple_tasks_and_protected_bodies(self):
        rows = self.check_pair(
            "02-MultiTask/ModeManagerLib.smc2",
            "b32d78997351510f785859179a2a06458b4b8aff85d768f9a4856d4c2b952d8a",
            "4fbd59e3", "NX102", programs=26, blocks=13, tasks=3, bodies=225, tables=226,
            protected=171, queries={
                "linked": ("find --type NexAssociatedProgram", "complete", 23),
                "init": ("text ModeManager_init --scope ProgramLoader --scope-type Program --whole-word", "complete", 1),
                "PrimaryTask": ("get PrimaryTask --field SequenceNumber", "complete", 7),
                "Subsystem": ("get Subsystem --field SequenceNumber", "complete", 4),
                "Service": ("get Service --field SequenceNumber", "complete", 12),
            })
        self.assertTrue(rows["init"][0]["location"].endswith(":L5"))
        for task in ("PrimaryTask", "Subsystem", "Service"):
            seq = [int(m["data"]["attributes"]["SequenceNumber"]) for m in rows[task]]
            self.assertCountEqual(seq, range(1, len(seq) + 1))

    def test_motion(self):
        rows = self.check_pair(
            "03-Motion/Simumatik_Introduction_to_Motion_Control.smc2",
            "ba18491909424973d833a98ac611bd1dd10ee219f623771f5ccc8f3dddadb2ac",
            "834656e5", "NX102", programs=4, blocks=2, tasks=1, bodies=6, tables=7,
            queries={
                "MC_Axis1": ("get MC_Axis1 --field NexAxisAxisNumber", "complete", 6),
                "MC_Axis2": ("get MC_Axis2 --field NexAxisAxisNumber", "complete", 6),
                "bindings": ("var _MC_AX --all", "complete", 4),
                "block": ("get SliderController --part both --chars 50000", "complete", 25),
            })
        bindings = {m["data"]["N"]: m["data"]["AT"] for m in rows["bindings"] if m["data"].get("AT")}
        for index, axis in enumerate(("MC_Axis1", "MC_Axis2")):
            values = {m["data"]["tag"]: m["data"]["text"] for m in rows[axis]}
            self.assertEqual((values["CurrentValue"], values["DefaultValue"]), (str(index), "0"))
            self.assertEqual(bindings[axis], f"MC://_MC_AX[{index}]")
