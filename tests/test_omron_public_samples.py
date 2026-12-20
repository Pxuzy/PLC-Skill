"""Optional, offline checks for the pinned projects in tests/fixtures/omron/README.md."""

import hashlib
from collections import Counter
import json
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/plc-omron-code-locator/scripts/smc2_query.py"
SAMPLES = ROOT / "tests/fixtures/omron/work"
sys.path.insert(0, str(SCRIPT.parent))

from verify_omron_ladder import compare, read_json, segments


class PublicProjectTests(unittest.TestCase):
    def check_st_exports(self, original, blocks, code, protected_blocks):
        """These pinned FB paths are unique. check_sources already verified raw rows and bodies."""
        refused = 0
        with TemporaryDirectory() as temp:
            for index, block in enumerate(blocks):
                path = Path(temp) / f"unit{index}.st"
                proc = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
                                       str(original), "get", block["id"], "--export-st", str(path)],
                                      capture_output=True, timeout=30)
                self.assertFalse(proc.stderr)
                self.assertLess(len(proc.stdout), 512)
                receipt = json.loads(proc.stdout)
                prefix = block["path"] + "/"
                if any(g["identity"]["path"].startswith(prefix) for g in code["coverage"]["skipped"]):
                    self.assertEqual((proc.returncode, receipt["code"]), (2, "encrypted"))
                    self.assertFalse(receipt["exported"] or path.exists())
                    refused += 1
                    continue
                self.assertEqual(proc.returncode, 0)
                self.assertTrue(receipt["verified"] and receipt["exported"])
                rows = [m for m in code["matches"] if m["identity"]["path"].startswith(prefix)]
                body, = [m["data"]["text"] for m in rows if m["format"] == "st"]
                raw = path.read_bytes()
                self.assertTrue(receipt["sha256"] == hashlib.sha256(raw).hexdigest())
                self.assertEqual(receipt["body_characters"], len(body))
                suffix = b"\n\n" + body.encode() + b"\nEND_FUNCTION_BLOCK\n"
                self.assertTrue(raw.endswith(suffix), "ST body bytes changed")
                expected, actual = [], []
                for row in rows:
                    if row["format"] == "slwd":
                        fields = dict(part.split("=", 1) for part in row["data"]["raw"].lstrip().split("\t") if part)
                        expected.append((fields.get("G") or row["data"]["GN"], fields["N"], fields["++D"]))
                lines = raw[:-len(suffix)].decode().splitlines()
                self.assertTrue(lines[0] == "FUNCTION_BLOCK " + block["name"])
                for line in lines[1:]:
                    if line.startswith("VAR"):
                        group = line.split()[0]
                    elif line.startswith("    "):
                        name, declaration = line.strip().split(" : ", 1)
                        actual.append((group, name, declaration.split(";", 1)[0].split(" := ", 1)[0]))
                self.assertTrue(actual == expected, "Variable group, order, name or type changed")
                self.assertEqual(receipt["variables"], len(expected))
                self.assertTrue(receipt["groups"] == Counter(row[0] for row in expected))
        self.assertEqual(refused, protected_blocks)

    def check_dat(self, original, copy, objects):
        """Cross-check binary fields against bytes, without loading vendor classes."""
        with ZipFile(original) as archive:
            entries = {n: archive.read(n) for n in archive.namelist() if n.endswith(".dat")}
        streams = {n: data for n, data in entries.items() if data.startswith(bytes.fromhex("0001000000FFFFFFFF"))}
        self.assertEqual(len(streams), 2)
        proxy, model = sorted(streams, key=lambda name: len(streams[name]))
        raw = streams[model]
        jobs = [["dat", name, "--full"] for name in (proxy, model)]
        keys = ["Size", "CycleUnit_", "StationAddress", "PdoMapping1600/", "SerialNo"]
        jobs.extend(["dat", model, "--field", key, "--full"] for key in keys)
        outputs = []
        for path in (original, copy):
            proc = subprocess.run([sys.executable, "-B", "-S", str(SCRIPT), str(path), "batch"],
                                  input=json.dumps(jobs).encode(), capture_output=True, timeout=30)
            self.assertFalse(proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["coverage"]["opened"], 2)
            self.assertEqual(result["coverage"]["read_bytes"], sum(map(len, streams.values())))
            self.assertEqual(len(result["results"]), len(jobs))
            outputs.append(result)
        self.assertTrue(outputs[0] == outputs[1], "DAT responses differ")
        results = outputs[0]["results"]
        for name, out, count in zip((proxy, model), results, (1, objects)):
            self.assertTrue(out["coverage"]["result_complete"] and out["status"] == "complete")
            entry, = out["evidence"]
            head = entry["nrbf"]
            self.assertEqual((head["object_count"], head["unparsed_bytes"]), (count, 0))
            self.assertEqual(streams[name][head["stream_end"] - 1], 11)
            self.assertEqual(head["stream_end"] + head["tail_bytes"], len(streams[name]))
            self.assertTrue(all("value" not in m["data"] and "attributes" not in m["data"] for m in out["matches"]))
        # Parse the trailer backwards from the UTF-16LE label, independent of the runtime reader.
        self.assertTrue(raw.endswith("@@@EcatMdelSourceFileInfo@@@".encode("utf-16le")))
        n, = struct.unpack_from("<I", raw, len(raw) - 60)
        second = ElementTree.fromstring(raw[-60 - n:-60])
        m = int(second.find("PartInformation").attrib["Size"])
        self.assertEqual(ElementTree.fromstring(raw[-60 - n - m:-60 - n]).tag, "EcatProjectEsiData")
        self.assertEqual(head["ecat_footer"]["xml_bytes"], [m, n])
        self.assertEqual(len(raw) - head["stream_end"], 60 + m + n)
        self.assertEqual(results[2]["matches"][0]["data"]["attributes"], {"Size": str(m)})
        for out, count in zip(results[3:6], (6, 2 if objects > 15 else 0, 12 if objects > 15 else 0)):
            self.assertTrue(out["coverage"]["result_complete"])
            self.assertEqual(len(out["matches"]), count)
            for match in out["matches"]:
                item = match["data"]
                a, b = map(int, re.findall(r"\d+", item.get("value_location", item["location"])))
                if item["type"] == "String":
                    self.assertEqual(raw[a], 6)
                    self.assertEqual(raw[a + 5], b - a - 6)
                    value = raw[a + 6:b].decode("utf-8")
                else:
                    value, = struct.unpack({"Boolean": "<?", "UInt16": "<H", "UInt32": "<I"}[item["type"]],
                                           raw[a:b])
                self.assertTrue(value == item["value"], "Field does not match its byte range")
        masked = results[-1]
        self.assertEqual(masked["status"], "partial" if objects > 15 else "not_found")
        self.assertEqual(len(masked["matches"]), 2 if objects > 15 else 0)
        self.assertTrue(all(x["data"]["redacted"] and "value" not in x["data"] for x in masked["matches"]))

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
                   queries, protected=0, model_objects=15):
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
        self.check_st_exports(original, results["blocks"]["matches"], results["all_code"],
                              protected_blocks=3 if protected else 0)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), digest)
        self.check_dat(original, copy, model_objects)
        for key, (_, status, count) in jobs.items():
            result = results[key]
            self.assertEqual(result["status"], status, key)
            self.assertEqual(result["coverage"]["total_matches"], count, key)
            if key == "logic":
                reference = read_json(SAMPLES.parent / "factory-ld-reference.json")
                report = compare(segments(result), reference)
                self.assertEqual(report["counts"], {"matched": 15, "missing": 472})
                self.assertEqual(report["status"], "incomplete")
                self.assertEqual(result["coverage"]["network"], {"candidate": 486, "unverified": 1})
                self.assertEqual(result["coverage"]["opened"], results["rungs"]["coverage"]["opened"])
                self.assertTrue(result["coverage"]["result_complete"])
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

    def check_networks(self, matches):
        """Check sources and parent sets independently under the stated grid assumption."""
        counts, gaps = Counter(), []
        for match in matches:
            source, graph = match["data"], match["logic"]["network"]
            cells, lines = source["CLs"], source["VLs"]
            if graph["status"] != "candidate":
                self.assertEqual(graph["status"], "unverified")
                self.assertTrue(graph["reason"] and not graph.get("nodes") and not graph.get("edges"))
                gaps.append((len(cells), len(lines)))
                continue
            self.assertTrue(graph["assumptions"] and graph["terminals"])
            self.assertEqual(len(graph["nodes"]), len(cells))
            self.assertEqual(len(graph["edges"]), len(cells) + len(lines))
            # Two rows touch the same junction iff every intervening unit is wired.
            vertical = {(v["X"], v.get("Y", 0)) for v in lines}
            for i, (node, raw) in enumerate(zip(graph["nodes"], cells)):
                field = f"CLs[{i}]"
                self.assertEqual(node["field"], field)
                x, y = raw.get("X", 0), raw.get("Y", 0)
                parents = [f"CLs[{j}]" for j, prev in enumerate(cells)
                           if prev.get("X", 0) + 1 == x and prev["__type"] != "ST"
                           and all((x, k) in vertical for k in range(*sorted((prev.get("Y", 0), y))))]
                self.assertCountEqual(node["inputs"], parents)
                counts.update(nodes=1, inputs=len(parents))
                if raw["__type"] not in ("F", "FB"):
                    continue
                self.assertTrue(node["name"] == raw["Name"] and node.get("instance") == raw.get("Var"))
                pairs = [(d, j, p) for d in ("In", "Out") for j, p in enumerate(raw[d])]
                self.assertEqual(len(node["pins"]), len(pairs))
                counts.update(calls=1, pins=len(pairs))
                for actual, (direction, j, pin) in zip(node["pins"], pairs):
                    self.assertTrue(actual["field"] == f"{field}.{direction}[{j}]")
                    self.assertTrue(actual["direction"] == direction and actual["arg"] == pin["Arg"])
                    self.assertTrue(actual["type"] == pin["__type"] and actual.get("value") == pin.get("Var"))
                    self.assertTrue(actual.get("data_type") == pin.get("Type"))
        self.assertCountEqual(gaps, [(187, 43)])
        self.assertEqual(counts, {"nodes": 1548, "inputs": 1083, "calls": 793, "pins": 3174})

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
        self.check_networks(rows["logic"])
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
            "834656e5", "NX102", programs=4, blocks=2, tasks=1, bodies=6, tables=7, model_objects=1069,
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
