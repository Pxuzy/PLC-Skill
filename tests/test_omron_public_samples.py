"""Optional, offline checks for the pinned projects in tests/fixtures/omron/README.md."""

import hashlib
from collections import Counter
import json
import subprocess
import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/plc-omron-code-locator/scripts/smc2_query.py"
SAMPLES = ROOT / "tests/fixtures/omron/work"


class PublicProjectTests(unittest.TestCase):
    def check_sources(self, archive, oem, code):
        """Independent oracle for these three pinned layouts, not a general SMC2 parser."""
        formats, expected = {}, {}
        for node in ElementTree.fromstring(archive.read(oem)).iter():
            if node.tag.rsplit("}", 1)[-1] != "Entity" or node.get("type") not in ("Variables", "PouBody"):
                continue
            member = f"{Path(oem).parent.as_posix()}/{node.get('id')}.xml"
            raw = archive.read(member)
            if node.get("type") == "Variables":
                lines = raw.decode("utf-8-sig").splitlines()
                self.assertTrue(lines[0].startswith("[SLWD"))
                formats[member] = "empty"
                for i, line in enumerate(lines, 1):
                    if line.lstrip().startswith("++D="):
                        formats[member] = "slwd"
                        expected[member, f"L{i}"] = line
            elif b"EncryptedFile" in raw:
                formats[member] = "encrypted"
            elif raw.startswith((b"{", b"\xef\xbb\xbf{")):
                formats[member] = "ladder"
                text = raw.decode("utf-8-sig")
                decoder = json.JSONDecoder()
                pos = number = 0
                while pos < len(text):
                    if text[pos].isspace() or text[pos] == "\ufeff":
                        pos += 1
                        continue
                    start = pos
                    row, pos = decoder.raw_decode(text, pos)
                    number += 1
                    expected[member, f"segment[{number}] chars[{start}:{pos}]"] = (number, row)
            else:
                formats[member] = "st"
                root = ElementTree.fromstring(raw)
                self.assertTrue(root.tag.rsplit("}", 1)[-1] == "StructuredTextModel" and len(root) == 1
                                and root[0].tag.rsplit("}", 1)[-1] == "Text")
                expected[member, "/StructuredTextModel[1]/Text[1]"] = root[0].text

        # Keep failure diagnostics free of project content, names and IDs.
        self.assertTrue(Counter((e["member"], e["format"]) for e in code["evidence"]) ==
                        Counter(formats.items()), "Member roles or formats differ")
        protected = {m for m, fmt in formats.items() if fmt == "encrypted"}
        gaps = code["coverage"]["skipped"]
        self.assertTrue(Counter(g["member"] for g in gaps) == Counter(protected))
        self.assertTrue(all(g["code"] == "encrypted" and g["reason"] and
                            g["identity"]["id"] == Path(g["member"]).stem for g in gaps))
        self.assertEqual(len(code["matches"]), len(expected))
        for hit in code["matches"]:
            member, loc, data = hit["member"], hit["location"], hit["data"]
            self.assertTrue((member, loc) in expected)
            self.assertTrue(hit["identity"]["id"] == Path(member).stem and hit["identity"]["path"])
            self.assertTrue(hit["format"] == formats[member])
            value = data.get("raw") if hit["format"] == "slwd" else data.get("text")
            if hit["format"] == "ladder":
                self.assertFalse(hit["data_truncated"])
                value = (hit["segment"], data)
            else:
                self.assertTrue(loc == data["location"])
            self.assertTrue(value == expected.pop((member, loc)), "Source or location differs")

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
            files = [(info.filename, info.file_size) for info in archive.infolist() if not info.is_dir()]
            names = archive.namelist()
            self.assertFalse(any(n.lower().endswith(".smc2") for n in names))
            oem, = [n for n in names if n.endswith(".oem")]
            self.assertEqual(oem, f"{Path(oem).stem}/{Path(oem).stem}.oem")

        jobs = {
            "inventory": ("members --full", "complete", len(files)),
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
        inventory = results["inventory"]
        self.assertTrue(inventory["coverage"]["result_complete"])
        self.assertEqual(inventory["coverage"]["opened"], 0)
        self.assertTrue(all(m["status"] == "listed" for m in inventory["matches"]))
        self.assertTrue(Counter((m["member"], m["size"]) for m in inventory["matches"]) == Counter(files))
        with ZipFile(original) as archive:
            self.check_sources(archive, oem, results["all_code"])
        for key, (_, status, count) in jobs.items():
            result = results[key]
            self.assertEqual(result["status"], status, key)
            self.assertEqual(result["coverage"]["total_matches"], count, key)
            if key == "all_code":
                cov = result["coverage"]
                self.assertEqual(cov["unread_targets"], protected)
                self.assertEqual(cov["search_complete"], not protected)
                self.assertEqual(cov["target_entities"], sum(cov[k] for k in
                                 ("searched_targets", "empty_targets", "partial_targets", "unread_targets")))
                self.assertEqual(cov["result_complete"], not protected)
                self.assertEqual(len(cov["skipped"]), protected)
                self.assertEqual(len(result["evidence"]), bodies + tables)
                self.assertFalse(cov["truncated"] or cov["skipped_truncated"])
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
                "logic": ("ladder Program0 --type Program --full --logic", "complete", 487),
                "draw": ("draw Program0 --type Program --full", "complete", 487),
                "all_code": ("get --all --part both --full", "complete", 1501),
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
        for key, derived in (("logic", "logic"), ("draw", "drawing")):
            for match, source in zip(rows[key], rows["rungs"]):
                self.assertTrue({k: v for k, v in match.items() if k != derived} == source)
                self.assertEqual(match[derived]["topology"], "unverified")
                if key == "draw":
                    self.assertTrue(match[derived]["sketch"])
        self.assertTrue(rows["rungs"] == [m for m in rows["all_code"] if m["format"] == "ladder"])
        for match in rows["logic"]:
            logic = match["logic"]
            self.assertEqual(logic["topology"], "unverified")
            if logic["status"] == "candidate":
                self.assertTrue(logic["assumptions"] and logic["expression"])
            else:
                self.assertTrue(logic["reason"] and logic["expression"] is None)
        self.assertEqual(Counter(m["logic"]["status"] for m in rows["logic"]),
                         {"candidate": 146, "unverified": 341})
        self.assertEqual(Counter(m["format"] for m in rows["all_code"]),
                         {"ladder": 487, "st": 12, "slwd": 1002})
        cells = [cell for m in rows["logic"] for cell in m["data"]["CLs"]]
        self.assertEqual(len(cells), 1735)
        self.assertEqual(sum(len(c.get(d, ())) for c in cells for d in ("In", "Out")), 3246)
        self.assertEqual(sum(len(m["data"]["VLs"]) for m in rows["logic"]), 284)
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
        segments = {(m["member"], m["segment"]): m["data"] for m in rows["rungs"]}
        for hit in rows["uses"] + rows["mentions"] + rows["ton_text"]:
            if hit["format"] == "ladder":
                value = segments[hit["member"], hit["segment"]]
                for component in hit["data"]["field_path"]:
                    value = value[component]
                self.assertTrue(hit["data"]["text"] in value.splitlines())
        call = rows["call"][0]["data"]["CLs"][1]
        self.assertEqual((call["Name"], call["Var"]), ("TON", "Teste"))

    def test_multiple_tasks_and_protected_bodies(self):
        rows = self.check_pair(
            "02-MultiTask/ModeManagerLib.smc2",
            "b32d78997351510f785859179a2a06458b4b8aff85d768f9a4856d4c2b952d8a",
            "4fbd59e3", "NX102", programs=26, blocks=13, tasks=3, bodies=225, tables=226,
            protected=171, queries={
                "linked": ("find --type NexAssociatedProgram", "complete", 23),
                "all_code": ("get --all --part both --full", "partial", 1566),
                "init": ("text ModeManager_init --scope ProgramLoader --scope-type Program --whole-word", "complete", 1),
                "PrimaryTask": ("get PrimaryTask --field SequenceNumber", "complete", 7),
                "Subsystem": ("get Subsystem --field SequenceNumber", "complete", 4),
                "Service": ("get Service --field SequenceNumber", "complete", 12),
            })
        self.assertTrue(rows["init"][0]["location"].endswith(":L5"))
        self.assertEqual(Counter(m["format"] for m in rows["all_code"]), {"st": 54, "slwd": 1512})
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
                "all_code": ("get --all --part both --full", "complete", 63),
                "param1": ("get 020d17ee --ext param --full", "complete", 2),
                "param2": ("get 318e087b --ext param --full", "complete", 2),
                "drive": ("get 3f14f7b9 --ext drive --full", "complete", 1),
                "motor": ("get 08b61836 --ext motor --full", "complete", 1),
                "axis1": ("get MC_Axis1 --ext xml --full", "complete", 1831),
                "axis2": ("get MC_Axis2 --ext xml --full", "complete", 1831),
                "block": ("get SliderController --part both --chars 50000", "complete", 25),
            })
        bindings = {m["data"]["N"]: m["data"]["AT"] for m in rows["bindings"] if m["data"].get("AT")}
        self.assertEqual(Counter(m["format"] for m in rows["all_code"]), {"st": 6, "slwd": 57})
        for key in ("param1", "param2"):
            self.assertEqual(rows[key][1]["data"]["tag"], "parameter")
            self.assertTrue({"index", "value"} <= rows[key][1]["data"]["attributes"].keys())
        for key in ("axis1", "axis2"):
            self.assertEqual(sum(m["data"]["tag"] == "CurrentValue" for m in rows[key]), 291)
        for index, axis in enumerate(("MC_Axis1", "MC_Axis2")):
            values = {m["data"]["tag"]: m["data"]["text"] for m in rows[axis]}
            self.assertEqual((values["CurrentValue"], values["DefaultValue"]), (str(index), "0"))
            self.assertEqual(bindings[axis], f"MC://_MC_AX[{index}]")
