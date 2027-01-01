"""End-to-end CLI checks using only synthetic offline archives."""
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "skills/plc-omron-code-locator/scripts/smc2_query.py"


def uid(n):
    return str(UUID(int=n))


def fixture():
    return {
        "meta.log": "unrelated first entry",
        "s/core.oem": f"""<sysmac xmlns="urn:test">
          <Entity id="{uid(1)}" type="Program" name="Main" DN="主程序">
            <ChildEntities>
              <Entity name="声明" id="{uid(2)}" type="Variables"/>
              <Entity name="Cycle" subtype="StructuredText" id="{uid(3)}" type="PouBody"/>
              <Entity name="Cycle" id="{uid(4)}" type="PouBody" subtype="MultipartLadder"/>
            </ChildEntities>
          </Entity>
          <Entity name="Tasks" type="TaskConfiguration" id="{uid(5)}">
            <Entity name="Job" id="{uid(6)}" type="NexTask"/>
          </Entity>
          <Entity type="Program" name="Other" id="{uid(7)}">
            <Entity type="PouBody" id="{uid(8)}" name="Missing"/>
          </Entity>
          <Entity type="PouBody" id="{uid(9)}" name="Secret"/>
        </sysmac>""",
        f"s/{uid(2)}.xml": "[SLWD version=1.0]\r\n+GN=VAR\r\n++D=BOOL\tN=xSample\tAT=%I0.00\tCom=中文$t说明",
        f"s/{uid(2)}.BookmarkGroup": "<ignored/>",
        f"s/{uid(3)}.xml": "<StructuredTextModel><Text>a:=1;&#xD;b:=xSample;</Text>"
                          "<Text>x:=i &lt; 5; // &amp;lt;</Text></StructuredTextModel>",
        f"s/{uid(4)}.xml": '\ufeff{"CMT":"文字说明","CLs":[{"__type":"LD","Var":"xSample","X":1,"Y":1}],'
                          '"VLs":[{"X":2,"Y":1}],"RRI":4,"LRI":0}'
                          '{"CLs":[{"__type":"IST","TXT":"// { }\\nheld:=xSample;"},'
                          '{"__type":"FB","Name":"Demo","In":[{"Arg":"IN","Var":"xSample"}]}]}',
        f"s/{uid(6)}.xml": '<data><Programs><AssociatedProgramData ProgramName="Main" SequenceNumber="2"/></Programs></data>',
        f"s/{uid(6)}.dat": '\ufeff  <MdpModule><PdoMapping Index="3"><PdoEntry BitOffset="1"/></PdoMapping></MdpModule>',
        f"s/{uid(9)}.xml": '<EncryptedFile>protected-text</EncryptedFile>',
        "s/a1b2c3d4.dat": bytes.fromhex("0001000000FFFFFFFF") + b"Sample.Core",
    }


class QueryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "示例 工程.smc2"
        self.data = fixture()

    def run_query(self, *args):
        with ZipFile(self.archive, "w") as z:
            for key, value in self.data.items():
                z.writestr(key, value)
        before = hashlib.sha256(self.archive.read_bytes()).digest()
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.archive), *args],
                             cwd=self.archive.parent, capture_output=True, encoding="utf8")
        self.assertIn(run.returncode, (0, 2), run.stderr)
        self.assertTrue(run.stdout.strip(), run.stderr)
        self.assertEqual(before, hashlib.sha256(self.archive.read_bytes()).digest())
        self.assertEqual(list(self.archive.parent.iterdir()), [self.archive])
        result = json.loads(run.stdout)
        self.assertTrue({"query", "matches", "identity", "location", "status", "coverage", "evidence"} <= result.keys())
        return result

    def test_host_paths_stay_out_of_results_and_file_errors(self):
        result = self.run_query("find", "Main")
        self.assertEqual(result["query"]["archive"], "file")
        self.assertNotIn(self.archive.name, json.dumps(result, ensure_ascii=False))
        self.assertEqual(result["location"], "s/core.oem")
        for path, expected in ((self.archive.parent, "directory"), (self.archive.parent / "missing.smc2", None)):
            run = subprocess.run([sys.executable, "-B", str(SCRIPT), str(path), "members"],
                                 capture_output=True, encoding="utf8")
            result = json.loads(run.stdout)
            self.assertNotIn(self.archive.parent.name, run.stdout + run.stderr)
            self.assertEqual(result["query"]["archive"], expected)
            self.assertEqual(result["status"], "complete" if expected else "error")

    def test_inventory_is_not_a_decode_claim(self):
        self.data.update({"aux/": b"", "aux/empty": b"", "aux/nested.zip": b"PK", "other.xyz": b"?"})
        result = self.run_query("members", "--full")
        expected = [(name, len(data.encode() if isinstance(data, str) else data))
                    for name, data in self.data.items() if not name.endswith("/")]
        self.assertCountEqual([(m["member"], m["size"]) for m in result["matches"]], expected)
        self.assertTrue(all(m.get("status") == "listed" for m in result["matches"]))
        self.assertTrue(result["coverage"]["result_complete"])
        self.assertEqual(result["coverage"]["opened"], 0)

    def test_minimal_reads_and_ambiguity(self):
        self.assertEqual(self.run_query("members", ".dat")["coverage"]["opened"], 0)
        self.assertEqual(self.run_query("list")["coverage"]["opened"], 1)
        found = self.run_query("find", "主程序")
        self.assertEqual(found["matches"][0]["path"], "/Main")
        self.assertEqual(found["coverage"]["opened"], 1)
        for key in ("Cycle", "00000000"):
            result = self.run_query("get", key)
            self.assertEqual(result["status"], "ambiguous")
            self.assertEqual(result["coverage"]["opened"], 1)
            self.assertGreater(len(result["matches"]), 1)
            for candidate in result["matches"]:
                self.assertEqual(candidate["identity"]["id"], candidate["id"])

    def test_type_enumeration_and_counts_use_only_the_index(self):
        programs = self.run_query("find", "--type", "Program")
        self.assertEqual([r["name"] for r in programs["matches"]], ["Main", "Other"])
        filters = ("--scope", "Main", "--type", "PouBody")
        counts = self.run_query("list", *filters)
        self.assertEqual(counts["evidence"][0]["types"], {"PouBody": 2})
        self.assertEqual(counts["matches"], [])
        bodies = self.run_query("find", *filters)
        self.assertEqual(bodies["status"], "complete")
        self.assertEqual([r["name"] for r in bodies["matches"]], ["Cycle", "Cycle"])
        self.assertEqual([r["id"] for r in bodies["matches"]], [uid(3), uid(4)])
        for result in (programs, counts, bodies):
            self.assertEqual(result["coverage"]["opened_paths"], ["s/core.oem"])
        first = self.run_query("find", *filters, "--limit", "1")
        self.assertEqual(first["status"], "partial")
        self.assertEqual(first["coverage"]["total_matches"], 2)
        second = self.run_query("find", *filters, "--limit", "1", "--offset", str(first["coverage"]["next_offset"]))
        self.assertEqual(first["matches"] + second["matches"], bodies["matches"])
        self.assertIsNone(second["coverage"]["next_offset"])

    def test_missing_scope_is_not_a_successful_empty_count(self):
        missing = self.run_query("list", "--scope", "MissingScope")
        self.assertEqual(missing["status"], "not_found")
        self.assertEqual(missing["evidence"], [])
        empty = self.run_query("list", "--scope", "Main", "--type", "NexTask")
        self.assertEqual(empty["status"], "complete")
        self.assertEqual(empty["evidence"][0]["types"], {})
        self.assertEqual(self.run_query("find", "--scope", "Main", "--type", "NexTask")["status"], "not_found")

    def test_scope_type_selects_root_without_filtering_its_children(self):
        self.data["s/core.oem"] = self.data["s/core.oem"].replace(
            "</sysmac>", f'<Entity type="NexAssociatedProgram" name="Main" id="{uid(20)}"/></sysmac>')
        scope = ("--scope", "Main", "--scope-type", "Program")
        for cmd in ("var", "text"):
            result = self.run_query(cmd, "xSample", "--scope", "Main")
            self.assertEqual(result["status"], "ambiguous")
            self.assertEqual({m["identity"]["type"] for m in result["matches"]},
                             {"NexAssociatedProgram", "Program"})
            resolved = self.run_query(cmd, "xSample", *scope)
            self.assertEqual(resolved["status"], "complete")
            self.assertEqual(resolved["identity"]["id"], uid(1))
            self.assertEqual(resolved["matches"], self.run_query(cmd, "xSample", "--scope", uid(1))["matches"])
        bodies = self.run_query("find", *scope, "--type", "PouBody")
        self.assertEqual([r["id"] for r in bodies["matches"]], [uid(3), uid(4)])
        empty = self.run_query("var", "absent", *scope)
        self.assertEqual(empty["status"], "not_found")
        self.assertEqual(empty["coverage"]["opened"], 2)
        self.assertEqual(self.run_query("list", "--scope", "Main", "--scope-type", "Function")["status"],
                         "not_found")
        self.data["s/core.oem"] = self.data["s/core.oem"].replace('name="Other"', 'name="Main"')
        ambiguous = self.run_query("var", "xSample", *scope)
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual([r["id"] for r in ambiguous["matches"]], [uid(1), uid(7)])
        self.assertEqual(ambiguous["coverage"]["opened"], 1)

    def test_declared_group_precedes_context_without_hiding_real_errors(self):
        key = f"s/{uid(2)}.xml"
        self.data[key] = ("[SLWD]\n+GN=VAR_INPUT\tGVT=EdgeInputOutputGroup\n"
                          "++D=BOOL\tN=xOut\tG=VAR_OUTPUT\n++D=INT\tN=index")
        result = self.run_query("get", "Main", "--part", "variables")
        self.assertEqual(result["status"], "complete")
        rows = [m["data"] for m in result["matches"]]
        self.assertEqual([d["group"] for d in rows], ["VAR_OUTPUT", "VAR_INPUT"])
        self.assertEqual((rows[0]["GN"], rows[0]["G"]), ("VAR_INPUT", "VAR_OUTPUT"))
        self.assertEqual(rows[0]["raw"], self.data[key].splitlines()[2])
        self.data[key] += "\n++D=BOOL\tN=x\tN=y"
        broken = self.run_query("get", "Main", "--part", "variables")
        self.assertEqual(broken["status"], "partial")
        self.assertIn("L5", broken["coverage"]["skipped"][0]["reason"])

    def test_whole_word_in_declarations(self):
        self.data[f"s/{uid(2)}.xml"] = "[SLWD version=1.0]\n+GN=VAR\n" + "\n".join(
            f"++D=UINT\tN={name}" for name in ("UINT1", "uint11", "uint1_2", "xuint1", "_uint1"))
        args = ("var", "uint1", "--scope", "Main")
        self.assertEqual(len(self.run_query(*args)["matches"]), 5)
        result = self.run_query(*args, "--whole-word")
        self.assertEqual([r["data"]["N"] for r in result["matches"]], ["UINT1"])
        self.assertIn("N", result["matches"][0]["data"]["matched_fields"])

    def test_whole_word_in_st_and_ladder_uses_literal_terms(self):
        self.data[f"s/{uid(3)}.xml"] = (
            "<StructuredTextModel><Text>uint11 := uint1_2;\n"
            "x := rack.UINT1[0];\ny := rackXuint10;\n// uint1</Text></StructuredTextModel>")
        self.data[f"s/{uid(4)}.xml"] = '{"CLs":[{"__type":"LD","Var":"uint12"},{"__type":"OUT","Var":"xDone"}]}'
        args = ("--scope", "Main")
        self.assertEqual(len(self.run_query("text", "uint1", *args)["matches"]), 5)
        words = self.run_query("text", "uint1", "XDONE", *args, "--whole-word")
        self.assertCountEqual([r["data"]["text"] for r in words["matches"]],
                              ["x := rack.UINT1[0];", "// uint1", "xDone"])
        literal = self.run_query("text", "rack.uint1[0]", *args, "--whole-word")
        self.assertEqual([r["data"]["text"] for r in literal["matches"]], ["x := rack.UINT1[0];"])

    def test_unicode_word_boundaries_and_name_only(self):
        self.data[f"s/{uid(2)}.xml"] = ("[SLWD]\n++D=BOOL\tN=启动\n++D=BOOL\tN=电机启动\n"
                                         "++D=BOOL\tN=启动完成\n++D=BOOL\tN=xRun\tCom=启动")
        self.data[f"s/{uid(3)}.xml"] = (
            "<StructuredTextModel><Text>电机启动\n启动\n启动完成\n轴.启动[0]\n启动xRun\nxRun启动"
            "</Text></StructuredTextModel>")
        scope = ("--scope", "Main")
        exact = self.run_query("var", "启动", "XRUN", *scope, "--name-only")
        self.assertEqual([m["data"]["N"] for m in exact["matches"]], ["启动", "xRun"])
        self.assertTrue(all(m["data"]["matched_fields"] == ["N"] for m in exact["matches"]))
        self.assertEqual(len(self.run_query("var", "启动", *scope, "--name-only")["matches"]), 1)
        self.assertEqual(len(self.run_query("var", "启动", *scope, "--whole-word")["matches"]), 2)
        self.assertEqual(len(self.run_query("var", "启动", *scope)["matches"]), 4)
        text = self.run_query("text", "启动", "xRun", *scope, "--whole-word")
        self.assertEqual([m["data"]["text"] for m in text["matches"]], ["启动", "轴.启动[0]"])
        self.assertEqual(text["status"], "complete")
        self.assertEqual(text["coverage"]["term_summary"],
                         [{"term": "启动", "records": 2}, {"term": "xRun", "records": 0}])

    def test_term_summary_counts_source_rows_before_paging(self):
        self.data[f"s/{uid(2)}.xml"] = ("[SLWD]\n++D=BOOL\tN=xStart\tCom=xStart xStart\n"
                                         "++D=BOOL\tN=xStop\tCom=xStart")
        args = ("var", "XStart", "xStart", "xStop", "missing", "--scope", "Main", "--limit", "1")
        first = self.run_query(*args)
        last = self.run_query(*args, "--offset", "1")
        for page in (first, last):
            cov = page["coverage"]
            self.assertEqual(page["status"], "partial")
            self.assertTrue(cov["search_complete"])
            self.assertEqual(cov["term_summary"], [{"term": "XStart", "records": 2},
                                                   {"term": "xStop", "records": 1},
                                                   {"term": "missing", "records": 0}])
        self.assertIsNone(last["coverage"]["next_offset"])
        data = last["matches"][0]["data"]
        self.assertIn("N", data["matched_fields"])
        self.assertIn("N", data["matched_fields_by_term"]["xstop"])
        self.assertNotIn("N", data["matched_fields_by_term"]["xstart"])
        self.assertIn("Com", data["matched_fields_by_term"]["xstart"])
        args = ("text", "xSample", "held", "--scope", "Main", "--limit", "1")
        for pos in ("0", "3"):
            cov = self.run_query(*args, "--offset", pos)["coverage"]
            self.assertEqual(cov["term_summary"], [{"term": "xSample", "records": 4},
                                                   {"term": "held", "records": 1}])
            self.assertEqual(cov["unique_source_records"], 4)

    def test_shared_members_keep_each_owner_and_count_each_source_once(self):
        self.data["s/core.oem"] = """<Entity name="Main" type="Program">
             <Entity name="A" type="PouBody" FilePath="shared.xml"/>
             <Entity name="B" type="PouBody" FilePath="shared.xml"/>
             <Entity name="C" type="PouBody" FilePath="other.xml"/>
             <Entity name="V1" type="Variables" FilePath="decl.xml"/>
             <Entity name="V2" type="Variables" FilePath="decl.xml"/>
           </Entity>"""
        self.data["s/shared.xml"] = self.data["s/other.xml"] = (
            "<StructuredTextModel><Text>xReady := xReady;\nxReady := TRUE;</Text></StructuredTextModel>")
        self.data["s/decl.xml"] = "[SLWD]\n++D=BOOL\tN=xReady"
        for cmd, total, unique in (("var", 2, 1), ("text", 6, 4)):
            page = self.run_query(cmd, "xReady", "--scope", "Main", "--limit", "1", "--offset", "1")
            cov = page["coverage"]
            self.assertTrue(cov["search_complete"])
            self.assertEqual((cov["total_matches"], cov["unique_source_records"]), (total, unique))
            self.assertEqual(cov["term_summary"], [{"term": "xReady", "records": unique}])
        full = self.run_query("text", "xReady", "--scope", "Main")
        self.assertEqual([m["identity"]["name"] for m in full["matches"]], list("AABBCC"))
        self.assertEqual(full["coverage"]["opened"], 3)
        both = self.run_query("get", "Main", "--part", "both")
        self.assertEqual([m["identity"]["name"] for m in both["matches"]], ["A", "B", "C", "V1", "V2"])
        self.assertEqual(both["coverage"]["unique_source_records"], 3)

    def test_text_excerpt_keeps_source_columns_and_original_prefix(self):
        for line, word, limit, column, incomplete in (
                (" " * 3050 + "xReady := TRUE;", "xReady", 3000, 3051, False),
                ("ß " + "xReady := TRUE;", "XREADY", 5, 3, False),
                ("x " + "a" * 161, "a" * 161, 2, 3, True)):
            with self.subTest(column=column):
                self.data[f"s/{uid(3)}.xml"] = f"<StructuredTextModel><Text>{line}</Text></StructuredTextModel>"
                args = ("text", word, "--scope", uid(3), "--whole-word", "--chars")
                result = self.run_query(*args, str(limit))
                self.assertTrue(result["coverage"]["search_complete"])
                row = result["matches"][0]["data"]
                self.assertEqual(row["text"], line[:limit])
                self.assertEqual(row["occurrences"][0]["column"], column)
                excerpt = row["excerpt"]
                start = excerpt["start_column"] - 1
                self.assertLessEqual(len(excerpt["text"]), 160)
                self.assertEqual(excerpt["text"], line[start:start + len(excerpt["text"])])
                self.assertEqual(excerpt["term_truncated"], incomplete)
                self.assertEqual(excerpt["hit_column"], column)
                self.assertTrue(excerpt["text"][column - 1 - start:].casefold().startswith(word[:160].casefold()))
                retry = self.run_query(*args, str(row["recommended_chars"]))["matches"][0]["data"]
                self.assertEqual(retry["text"], line)
                self.assertNotIn("excerpt", retry)
        self.data[f"s/{uid(3)}.xml"] = "<StructuredTextModel><Text>ß long</Text></StructuredTextModel>"
        visible = self.run_query("text", "ss", "--scope", uid(3), "--chars", "1")
        self.assertNotIn("excerpt", visible["matches"][0]["data"])

    def test_term_beyond_occurrence_cap_still_has_an_excerpt_and_count(self):
        line = "x " * 1025 + "xLate"
        self.data[f"s/{uid(3)}.xml"] = f"<StructuredTextModel><Text>{line}</Text></StructuredTextModel>"
        result = self.run_query("text", "x", "xLate", "--scope", uid(3), "--whole-word", "--chars", "2050")
        cov = result["coverage"]
        self.assertTrue(cov["search_complete"])
        self.assertTrue(cov["occurrences_truncated"])
        self.assertEqual(cov["term_summary"], [{"term": "x", "records": 1}, {"term": "xLate", "records": 1}])
        self.assertEqual(result["matches"][0]["data"]["excerpt"]["hit_column"], 2051)

    def test_invalid_query_options_fail_before_opening_project(self):
        for args in (("var", "--scope", "Main"), ("text", "--all"), ("find",),
                     ("get", "--all"), ("get", "Main", "--part", "both", "--all"),
                     ("get", "Main", "--full", "--limit=2"), ("members", "--full", "--chars", "1"),
                     ("xref", "word"), ("get", "Main", "--logic"), ("config",),
                     ("members", "--export", "result.txt"),
                     ("find", "--type", " "), ("find", "Main", "--whole-word"), ("list", "--whole-word"),
                     ("text", "x", "--all", "--name-only"), ("find", "Main", "--name-only"),
                     ("find", "Main", "--scope-type", "Program"), ("batch", "--chars", "3000"),
                     ("var", "x", "--scope", "Main", "--scope-type", " ")):
            with self.subTest(args=args):
                run = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.archive), *args],
                                     capture_output=True)
                self.assertEqual(run.returncode, 2)
                self.assertFalse(run.stderr)
                receipt = json.loads(run.stdout)
                self.assertEqual(receipt["status"], "error")
                self.assertTrue(receipt["error"])
                self.assertEqual(receipt["coverage"]["opened"], 0)

    def test_search_type_is_a_role_not_a_scope(self):
        for cmd, role in (("var", "Variables"), ("text", "PouBody")):
            run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT), str(self.archive),
                                  cmd, "xSample", "--all", "--type", "Program"],
                                 capture_output=True, encoding="utf8")
            self.assertEqual(run.returncode, 2)
            self.assertFalse(run.stderr)
            receipt = json.loads(run.stdout)
            self.assertEqual(receipt["status"], "error")
            self.assertIn(role, receipt["error"])
            self.assertIn("--scope-type", receipt["error"])
            self.assertNotIn(self.archive.name, run.stdout)
            good = self.run_query(cmd, "xSample", "--scope", "Main", "--scope-type", "Program",
                                  "--type", role.lower())
            self.assertEqual(good["status"], "complete")
            self.assertTrue(good["coverage"]["search_complete"])

    def test_fuzzy_name_miss_returns_near_candidates(self):
        self.data["s/core.oem"] = self.data["s/core.oem"].replace(
            "</sysmac>",
            f'<Entity name="FB_WindSafetyCheck" type="FunctionBlock" id="{uid(20)}"/></sysmac>')
        for term in ("FB_WindSafetyChek", "FBWindSafetyCheck",
                     "WindSaftey", "风速报警"):
            with self.subTest(term=term):
                out = self.run_query("find", term)
                self.assertEqual(out["status"], "not_found")
                names = [s["name"] for s in out["suggestions"]]
                self.assertIn("FB_WindSafetyCheck", names)
        got = self.run_query("get", "FB_WindSafetyChek")
        self.assertEqual(got["status"], "not_found")
        self.assertEqual(got["suggestions"][0]["name"], "FB_WindSafetyCheck")
        exact = self.run_query("find", "FB_WindSafetyCheck")
        self.assertEqual(exact["status"], "complete")
        self.assertNotIn("suggestions", exact)

    def test_stdout_budget_caps_full_output_with_resume_hint(self):
        self.data[f"s/{uid(3)}.xml"] = (
            "<StructuredTextModel><Text>" + "a:=1;\n" * 120000 +
            "</Text></StructuredTextModel>")
        with ZipFile(self.archive, "w") as z:
            for key, value in self.data.items():
                z.writestr(key, value)
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.archive),
                              "get", "--all", "--part", "both", "--full"],
                             capture_output=True)
        self.assertLessEqual(len(run.stdout), 500_000)
        out = json.loads(run.stdout)
        self.assertEqual(out["status"], "partial")
        self.assertTrue(out["coverage"]["output_limited"])
        self.assertIn("output_limit", out["partial_reasons"])

    def test_parameter_error_is_json_on_stdout(self):
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT),
                              str(self.archive), "find", "Main", "--limit", "100000"],
                             capture_output=True, encoding="utf8")
        self.assertEqual(run.returncode, 2)
        self.assertFalse(run.stderr)
        receipt = json.loads(run.stdout)
        self.assertEqual(receipt["status"], "error")
        self.assertIn("limit", receipt["error"])
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPT),
                              str(self.archive), "find", "Main", "--unknown=fixture-secret"],
                             capture_output=True, encoding="utf8")
        self.assertEqual(json.loads(run.stdout)["status"], "error")
        self.assertNotIn("fixture-secret", run.stdout + run.stderr)

    def test_search_missing_scope_zero_roles_and_ambiguity(self):
        missing = self.run_query("text", "x", "--scope", "Nowhere")
        self.assertEqual(missing["status"], "not_found")
        self.assertEqual(missing["coverage"]["skipped"][0]["code"], "scope_not_found")
        ambiguous = self.run_query("text", "x", "--scope", "Cycle")
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual(ambiguous["coverage"]["unique_source_records"], 0)
        self.assertEqual(ambiguous["coverage"]["term_summary"], [{"term": "x", "records": 0}])
        for result in (missing, ambiguous):
            self.assertFalse(result["coverage"]["search_complete"])
        self.data["s/core.oem"] = '<Entity name="Main" type="Program"/>'
        for scope in (("--all",), ("--scope", "Main")):
            result = self.run_query("text", "x", *scope)
            cov = result["coverage"]
            self.assertEqual((result["status"], cov["target_entities"], cov["opened"]), ("partial", 0, 1))
            self.assertFalse(cov["search_complete"])
            self.assertIn("no_target_role", [issue["code"] for issue in cov["skipped"]])

    def test_search_checks_nearest_owner_before_filtering_roles(self):
        self.data["s/core.oem"] = f"""<Entity name="Unit" type="Folder">
            <Entity type="Program" name="Parent">
              <Entity type="Folder"><Entity type="FunctionBlock" name="Child">
                <Entity type="Folder"><Entity type="PouBody" id="{uid(3)}"/></Entity>
              </Entity></Entity>
            </Entity>
            <Entity type="Function" name="MissingFile"><Entity type="PouBody" id="{uid(8)}"/></Entity>
            <Entity type="Variables" name="Global" id="{uid(2)}"/>
          </Entity>"""
        for scope in (("--all",), ("--scope", "Unit")):
            result = self.run_query("text", "xSample", *scope, "--type", "PouBody")
            cov = result["coverage"]
            self.assertEqual((result["status"], cov["total_matches"], cov["target_entities"]), ("partial", 1, 2))
            self.assertEqual((cov["opened"], cov["unread_targets"]), (2, 1))
            self.assertFalse(cov["search_complete"])
            self.assertEqual([(r["code"], r["identity"]["name"]) for r in cov["skipped"]],
                             [("missing_body", "Parent"), ("missing_member", "")])
        self.assertEqual(self.run_query("text", "xSample", "--scope", "Parent")["matches"], [])
        self.assertEqual(self.run_query("text", "xSample", "--scope", "Child")["status"], "complete")
        self.assertEqual(self.run_query("var", "xSample", "--scope", "Global")["status"], "complete")
        declarations = self.run_query("var", "xSample", "--all")
        self.assertEqual(declarations["status"], "partial")
        self.assertEqual(len(declarations["matches"]), 1)
        self.assertEqual([r["code"] for r in declarations["coverage"]["skipped"]], ["missing_variables"] * 3)

    def test_search_empty_mixed_and_unread_contents(self):
        empty = "<StructuredTextModel><Text/></StructuredTextModel>"
        self.data[f"s/{uid(4)}.xml"] = empty
        for word, status in (("xSample", "complete"), ("unknown", "not_found")):
            result = self.run_query("text", word, "--scope", "Main")
            cov = result["coverage"]
            self.assertEqual(result["status"], status)
            self.assertTrue(cov["search_complete"])
            self.assertEqual((cov["searched_targets"], cov["empty_targets"], cov["skipped"]), (1, 1, []))
        self.data[f"s/{uid(3)}.xml"] = empty
        result = self.run_query("text", "x", "--scope", "Main")
        self.assertEqual((result["status"], result["coverage"]["empty_targets"]), ("empty", 2))
        self.assertTrue(result["coverage"]["search_complete"])
        self.data[f"s/{uid(2)}.xml"] = "[SLWD]\n+GN=VAR"
        self.assertEqual(self.run_query("var", "x", "--scope", "Main")["status"], "empty")
        del self.data[f"s/{uid(3)}.xml"]
        result = self.run_query("text", "x", "--scope", "Main")
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["coverage"]["search_complete"])
        self.assertEqual(self.run_query("text", "x", "--scope", "Secret")["status"], "encrypted")

    def test_empty_payload_must_be_compatible_with_selected_role(self):
        self.data[f"s/{uid(3)}.xml"] = "[SLWD]\n+GN=VAR"
        self.data[f"s/{uid(2)}.xml"] = "<StructuredTextModel><Text/></StructuredTextModel>"
        for command, target in (("text", uid(3)), ("var", uid(2))):
            with self.subTest(command=command):
                result = self.run_query(command, "xSample", "--scope", target)
                self.assertEqual(result["status"], "unsupported")
                self.assertFalse(result["coverage"]["search_complete"])
                self.assertEqual(result["coverage"]["empty_targets"], 0)
                self.assertEqual(result["coverage"]["unread_targets"], 1)

    def test_direct_role_scope_does_not_expand_to_nested_pou(self):
        self.data["s/core.oem"] = f"""<Entity type="Variables" id="{uid(2)}">
            <Entity type="FunctionBlock" name="Other">
              <Entity type="Variables" id="{uid(10)}"/>
              <Entity type="PouBody" id="{uid(3)}"/>
            </Entity>
          </Entity>"""
        self.data[f"s/{uid(10)}.xml"] = "[SLWD]\n++D=INT\tN=unrelated"
        result = self.run_query("var", "unrelated", "--scope", uid(2))
        self.assertEqual(result["status"], "not_found")
        self.assertEqual(result["coverage"]["opened_paths"], ["s/core.oem", f"s/{uid(2)}.xml"])
        self.assertTrue(result["coverage"]["search_complete"])
        text = self.run_query("text", "xSample", "--scope", uid(2))
        self.assertEqual(text["status"], "partial")
        self.assertEqual(text["coverage"]["opened"], 1)
        self.assertFalse(text["coverage"]["search_complete"])

    def test_unread_or_partially_parsed_targets_cannot_prove_absence(self):
        self.data[f"s/{uid(4)}.xml"] = "<broken"
        result = self.run_query("text", "absent", "--scope", "Main")
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["coverage"]["search_complete"])
        self.assertEqual(result["coverage"]["skipped"][0]["code"], "parse_failed")
        self.data[f"s/{uid(2)}.xml"] += "\n++D=BOOL\tN=a\tN=b"
        partial = self.run_query("var", "xSample", "absent", "--scope", "Main")
        self.assertEqual(partial["status"], "partial")
        cov = partial["coverage"]
        self.assertFalse(cov["search_complete"])
        self.assertEqual(cov["partial_targets"], 1)
        self.assertEqual(cov["skipped"][0]["code"], "partial_parse")
        self.assertEqual(cov["term_summary"], [{"term": "xSample", "records": 1}, {"term": "absent", "records": 0}])

    def test_damaged_declaration_cannot_prove_absence_or_hide_valid_neighbors(self):
        member = f"s/{uid(2)}.xml"
        for good in ("", "++D=BOOL\tN=Real\n"):
            self.data[member] = "[SLWD]\n+GN=VAR\n" + good + "+D=BOOL\tN=Faint"
            for job in (("var", "Faint", "--scope", "Main", "--name-only"),
                        ("get", uid(2)), ("get", "--all", "--part", "variables")):
                result = self.run_query(*job, "--full")
                cov = result["coverage"]
                self.assertEqual(result["status"], "partial")
                self.assertFalse(cov["result_complete"])
                if "search_complete" in cov:
                    self.assertFalse(cov["search_complete"])
                    self.assertEqual(cov["partial_targets"] + cov["unread_targets"], 1)
                    self.assertEqual(cov["empty_targets"], 0)
                gap, = [g for g in cov["skipped"] if g["member"] == member]
                self.assertEqual((gap["code"], gap["location"]),
                                 ("malformed_declaration", "L4" if good else "L3"))
                self.assertNotIn("Faint", gap["reason"])
                self.assertEqual([m["data"]["N"] for m in result["matches"]],
                                 ["Real"] if good and job[0] == "get" else [])

    def test_every_bad_segment_is_disclosed_or_explicitly_counted_as_omitted(self):
        member = f"s/{uid(4)}.xml"
        self.data[member] = '{"CLs":[]}' + '{"CLs":1}' * 45 + '{"CLs":[]}'
        for flags, count in [((), 40), (("--full",), 45)]:
            out = self.run_query("ladder", uid(4), *flags)
            cov = out["coverage"]
            self.assertEqual(out["status"], "partial")
            self.assertFalse(cov["result_complete"])
            self.assertEqual([m["segment"] for m in out["matches"]], [1, 47])
            self.assertEqual(cov["issues"]["partial"], 45)
            self.assertEqual(cov["skipped_truncated"], count != 45)
            self.assertEqual(len(cov["skipped"]), count)
            for index, issue in enumerate(cov["skipped"], 2):
                self.assertEqual((issue["member"], issue["code"]), (member, "partial_parse"))
                self.assertTrue(issue["reason"].startswith(f"segment[{index}] "))

    def test_long_gap_reason_cannot_look_like_an_unabridged_report(self):
        self.data[f"s/{uid(3)}.xml"] = (
            "<data><" + "x" * 510 + "><StructuredTextModel>opaque</StructuredTextModel></" +
            "x" * 510 + "></data>")
        result = self.run_query("get", uid(3), "--full")
        cov = result["coverage"]
        self.assertFalse(cov["result_complete"])
        self.assertTrue(cov["skipped_truncated"])
        self.assertTrue(cov["skipped"][0]["reason_truncated"])
        self.assertEqual(len(cov["skipped"][0]["reason"]), 500)

    def test_roles_scope_and_escaping(self):
        result = self.run_query("get", "Main", "--part", "body")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["coverage"]["opened"], 3)
        self.assertEqual(len(result["matches"]), 4)
        self.assertEqual(result["matches"][0]["data"]["text"].splitlines(), ["a:=1;", "b:=xSample;"])
        self.assertIn("&lt;", result["matches"][1]["data"]["text"])
        result = self.run_query("var", "中文", "%I0.00", "--scope", "Main")
        self.assertEqual(result["coverage"]["opened"], 2)
        self.assertEqual(result["matches"][0]["data"]["N"], "xSample")
        self.assertEqual(len(result["matches"]), 1)
        result = self.run_query("text", "xSample", "--scope", "Main")
        self.assertEqual(result["coverage"]["opened"], 3)
        self.assertEqual(len(result["matches"]), 4)
        self.assertIn("In[0].Var", json.dumps(result))
        self.assertEqual(self.run_query("text", "absent", "--scope", "Main")["status"], "not_found")
        self.assertEqual(self.run_query("text", "absent", "--all")["status"], "partial")

    def test_segments_and_preview(self):
        result = self.run_query("ladder", uid(4), "--limit", "1")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["coverage"]["total_matches"], 2)
        result = self.run_query("draw", uid(4), "--segment", "1")
        self.assertIn("sketch", result["matches"][0]["drawing"])
        self.assertNotIn("sketch", result["matches"][0]["data"])
        missing = self.run_query("ladder", uid(4), "--segment", "99")
        self.assertEqual(missing["status"], "not_found")
        self.assertEqual(missing["available_segments"], [1, 2])
        self.assertEqual(missing["coverage"]["segment_range"], [1, 2])
        beyond = self.run_query("ladder", uid(4), "--limit", "1", "--offset", "99")
        self.assertEqual(beyond["status"], "complete")
        self.assertEqual(beyond["partial_reasons"], [])
        self.assertTrue(beyond["coverage"]["offset_beyond_total"])
        self.assertFalse(beyond["coverage"]["truncated"])

    def test_ladder_and_draw_default_to_program_over_task_mirror(self):
        self.data["s/core.oem"] = self.data["s/core.oem"].replace("</sysmac>", f"""
          <Entity type="Program" name="LadderMain" id="{uid(20)}">
            <Entity type="PouBody" name="Cycle" subtype="MultipartLadder" id="{uid(21)}"/>
          </Entity>
          <Entity type="TaskConfiguration" name="Tasks2" id="{uid(24)}">
            <Entity type="NexAssociatedProgram" name="LadderMain" id="{uid(22)}">
              <Entity type="PouBody" name="Cycle" subtype="MultipartLadder" id="{uid(23)}"/>
            </Entity>
          </Entity></sysmac>""")
        self.data[f"s/{uid(21)}.xml"] = self.data[f"s/{uid(23)}.xml"] = self.data[f"s/{uid(4)}.xml"]
        for cmd in ("ladder", "draw"):
            result = self.run_query(cmd, "LadderMain")
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["identity"]["id"], uid(20))
            self.assertEqual(len(result["matches"]), 2)
        # Explicit type, ID and full path still reach the mirror itself.
        for target in (("LadderMain", "--type", "NexAssociatedProgram"),
                       (uid(22),), ("/Tasks2/LadderMain",)):
            result = self.run_query("ladder", *target)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["identity"]["id"], uid(22))
        # Fuzzy suggestions drop the task mirror when the Program is present.
        fuzzy = self.run_query("ladder", "LadderMai")
        self.assertEqual([x["name"] for x in fuzzy["suggestions"]], ["LadderMain"])
        self.assertEqual(fuzzy["suggestions"][0]["type"], "Program")
        # No Program candidate falls back to the full pool.
        fallback = self.run_query("ladder", "Cycle")
        self.assertEqual(fallback["status"], "ambiguous")
        self.assertTrue(all(m["identity"]["type"] == "PouBody" for m in fallback["matches"]))
        # Duplicate Programs stay ambiguous, without the mirror as a candidate.
        self.data["s/core.oem"] = self.data["s/core.oem"].replace('name="Other"', 'name="LadderMain"')
        duplicate = self.run_query("ladder", "LadderMain")
        self.assertEqual(duplicate["status"], "ambiguous")
        self.assertEqual([m["identity"]["type"] for m in duplicate["matches"]],
                         ["Program", "Program"])

    def test_partial_reasons_separate_paging_from_real_gaps(self):
        complete = self.run_query("find", "Main")
        self.assertEqual((complete["status"], complete["partial_reasons"]), ("complete", []))
        page = self.run_query("find", "--type", "PouBody", "--limit", "1")
        self.assertEqual((page["status"], page["partial_reasons"]), ("partial", ["pagination"]))
        clipped = self.run_query("get", "Main", "--part", "body", "--chars", "5")
        self.assertEqual(clipped["status"], "partial")
        self.assertEqual(clipped["partial_reasons"], ["truncated_records"])
        encrypted = self.run_query("get", "Secret")
        self.assertEqual((encrypted["status"], encrypted["partial_reasons"]),
                         ("encrypted", ["encrypted"]))
        missing = self.run_query("get", "Other", "--part", "body")
        self.assertEqual((missing["status"], missing["partial_reasons"]),
                         ("partial", ["missing_member"]))
        both = self.run_query("get", "--all", "--part", "both", "--limit", "1")
        self.assertEqual(both["status"], "partial")
        self.assertEqual(both["partial_reasons"][0], "pagination")
        self.assertIn("encrypted", both["partial_reasons"])
        self.assertIn("missing_member", both["partial_reasons"])

    def test_ladder_source_keys_cannot_replace_metadata_or_derived_results(self):
        raw = {"CLs": [{"__type": "LD", "Var": "Start", "X": 0, "Y": 0},
                       {"__type": "ST", "Var": "Run", "X": 1, "Y": 0}],
               "location": "sourceLocation", "segment": 1, "data": {"extra": True},
               "drawing": {"sketch": "original"}, "logic": {"status": "confirmed"},
               "sketch": "original", "topology": "verified", "truncated": True}
        prefix, payload = '{"CLs":[]}\n', json.dumps(raw)
        self.data[f"s/{uid(4)}.xml"] = prefix + payload
        for job in (("get", uid(4)), ("ladder", uid(4), "--segment", "2"),
                    ("draw", uid(4), "--segment", "2", "--logic")):
            result = self.run_query(*job, "--full")
            self.assertTrue(result["coverage"]["result_complete"])
            hit = result["matches"][-1]
            self.assertEqual(hit["segment"], 2)
            self.assertEqual(hit["location"], f"segment[2] chars[{len(prefix)}:{len(prefix + payload)}]")
            self.assertEqual(hit["data"], raw)
            self.assertFalse(hit["data_truncated"])
            if job[0] == "draw":
                self.assertEqual(hit["drawing"]["topology"], "unverified")
                self.assertIn("LD:Start", hit["drawing"]["sketch"])
                self.assertEqual(hit["logic"]["status"], "unverified")
            else:
                self.assertNotIn("drawing", hit)
                self.assertNotIn("logic", hit)
        result = self.run_query("get", uid(4), "--field", "chars[")
        self.assertEqual(result["matches"], [])

    def test_native_location_and_segment_are_searchable_but_generated_offsets_are_not(self):
        raw = {"CLs": [], "location": "Native", "segment": "Native"}
        self.data[f"s/{uid(4)}.xml"] = json.dumps(raw)
        hits = self.run_query("text", "Native", "chars", "StructuredTextModel", "--scope", "Main")
        self.assertEqual([m["data"]["field_path"] for m in hits["matches"]], [["location"], ["segment"]])
        self.assertTrue(all(m["segment"] == 1 for m in hits["matches"]))

    def test_full_single_pass_preserves_original_segments_and_logic_is_separate(self):
        row = {"CLs": [{"__type": "LD", "Var": "Input"}, {"__type": "ST", "Var": "Run", "X": 1}],
               "VLs": [], "LRI": 2, "RRI": 3}
        source = [row] * 505 + [dict(row, CMT="说明" * 3500), dict(row, logic={"status": "fake"})]
        self.data[f"s/{uid(4)}.xml"] = "".join(json.dumps(s, ensure_ascii=False) for s in source)
        first = self.run_query("ladder", uid(4))
        self.assertEqual(first["coverage"]["next_offset"], 40)
        self.assertFalse(first["coverage"]["result_complete"])
        # 507 logic-annotated segments exceed the 500 KB stdout budget:
        # the first page is partial and the rest resumes via next_offset.
        out = self.run_query("ladder", uid(4), "--logic", "--full")
        self.assertEqual(out["status"], "partial")
        cov = out["coverage"]
        self.assertTrue(cov["output_limited"])
        self.assertFalse(cov["result_complete"])
        self.assertEqual(cov["opened"], 2)
        collected = list(out["matches"])
        while cov["next_offset"] is not None:
            page = self.run_query("ladder", uid(4), "--logic", "--full",
                                  "--offset", str(cov["next_offset"]))
            collected.extend(page["matches"])
            cov = page["coverage"]
        self.assertEqual(len(collected), 507)
        out = dict(out, matches=collected)
        for number, (expected, match) in enumerate(zip(source, out["matches"]), 1):
            self.assertEqual(match["segment"], number)
            self.assertTrue(match["data"] == expected)
        self.assertEqual(out["matches"][0]["logic"]["expression"], "Run := Input;")
        self.assertIsNone(out["matches"][-1]["logic"]["expression"])

    def test_logic_network_candidates_and_gaps_are_not_source_or_st_expressions(self):
        function = {"__type": "F", "Name": "=", "PL": True, "Ix": 3,
                    "In": [{"__type": "PF", "Arg": "EN"},
                           {"__type": "PRM", "Arg": "In1", "Type": "INT", "Var": "Step"},
                           {"__type": "PRM", "Arg": "In2", "Type": "INT", "Var": "INT#5", "Ix": 1}],
                    "Out": [{"__type": "PF", "Arg": ""}]}
        coil = {"__type": "ST", "Var": "Ready", "X": 1, "Ix": 2}
        row = {"CLs": [function, coil], "VLs": [], "LRI": 4, "RRI": 5}
        bad = dict(row, CLs=[dict(function, Name="UnknownBlock"), coil])
        self.data[f"s/{uid(4)}.xml"] = json.dumps(row) + json.dumps(bad)
        plain = self.run_query("ladder", uid(4), "--full")
        self.assertNotIn("network", plain["coverage"])
        for cmd in ("ladder", "draw"):
            result = self.run_query(cmd, uid(4), "--logic", "--full")
            self.assertEqual(result["coverage"]["network"], {"candidate": 1, "unverified": 1})
            self.assertEqual(result["coverage"]["logic"], {"candidate": 1, "unverified": 1})
            self.assertEqual(result["coverage"]["opened"], 2)
            self.assertTrue(result["coverage"]["result_complete"])
            self.assertEqual([m["data"] for m in result["matches"]], [row, bad])
            first, second = (m["logic"] for m in result["matches"])
            self.assertIn("candidate call", first["expression"])
            self.assertIn("semantics unverified", first["expression"])
            self.assertEqual(first["network"]["status"], "candidate")
            self.assertEqual(first["network"]["nodes"][0]["kind"], "comparison")
            self.assertEqual(second["network"]["status"], "unverified")
            self.assertNotIn("UnknownBlock", second["network"]["reason"])
        clipped = self.run_query("ladder", uid(4), "--logic", "--chars", "20", "--segment", "1")
        self.assertFalse(clipped["coverage"]["result_complete"])
        self.assertEqual(clipped["coverage"]["network"], {"unverified": 1})
        self.assertNotIn("nodes", clipped["matches"][0]["logic"]["network"])
        self.assertNotIn("INT#5", json.dumps(clipped["matches"]))
        self.data[f"s/{uid(4)}.xml"] += '{"CLs":123}'
        partial = self.run_query("ladder", uid(4), "--logic", "--full")
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["coverage"]["network"], {"unverified": 2})
        self.assertTrue(all("nodes" not in m["logic"]["network"] for m in partial["matches"]))

    def test_clipped_draw_does_not_reveal_operands_from_hidden_source(self):
        row = {"CLs": [{"__type": "LD", "X": 0, "Y": 0, "Var": "Start"},
                       {"__type": "ST", "X": 1, "Y": 0, "Var": "HiddenCoil"}]}
        self.data[f"s/{uid(4)}.xml"] = json.dumps(row)
        out = self.run_query("draw", uid(4), "--logic", "--chars", "15")
        self.assertEqual(out["coverage"]["logic"], {"unverified": 1})
        self.assertNotIn("HiddenCoil", json.dumps(out))
        self.assertIsNone(out["matches"][0]["drawing"]["sketch"])
        self.assertTrue(out["matches"][0]["drawing"]["reason"])

    def test_all_parts_never_hide_missing_roles_clips_or_protection(self):
        self.data[f"s/{uid(3)}.xml"] = "<StructuredTextModel><Text>" + "a" * 500001 + "</Text></StructuredTextModel>"
        out = self.run_query("get", "--all", "--part", "both", "--full")
        cov = out["coverage"]
        self.assertEqual(out["status"], "partial")
        self.assertFalse(cov["result_complete"] or cov["search_complete"])
        self.assertEqual((cov["truncated_records"], cov["missing_roles"], cov["unread_targets"]), (1, 1, 2))
        self.assertLessEqual({"missing_variables", "encrypted", "missing_member"},
                             {x["code"] for x in cov["skipped"]})
        # The 500 KB stdout budget clips this page and says how to resume.
        self.assertTrue(cov["output_limited"])
        self.assertIn("output_limit", out["partial_reasons"])
        self.assertNotIn("protected-text", json.dumps(out))
        self.data["other/core.oem"] = self.data["s/core.oem"]
        out = self.run_query("get", "--all", "--part", "both", "--full")
        self.assertEqual(out["status"], "ambiguous")
        self.assertFalse(out["coverage"]["search_complete"] or out["coverage"]["result_complete"])

    def test_mixed_model_and_casefolded_word_boundaries(self):
        self.data[f"s/{uid(3)}.xml"] = (
            '<data><StructuredTextModel><Text>İMotor := FALSE;</Text></StructuredTextModel>'
            '<StructuredTextModel type="string">Motor := TRUE;</StructuredTextModel></data>')
        out = self.run_query("text", "Motor", "--whole-word", "--scope", "Main", "--full")
        row, = out["matches"]
        self.assertIn("/StructuredTextModel[2]/string", row["location"])
        self.assertTrue(out["coverage"]["result_complete"])

    def test_drive_files_are_scoped_and_do_not_substitute_for_code(self):
        self.data[f"s/{uid(6)}.param"] = '<parameters><parameter index="7" value="42"/></parameters>'
        self.data[f"s/{uid(6)}.driveConn"] = (
            '<connection serialNumber="HIDDEN"><Certificate>HIDDEN</Certificate>'
            '<address>HIDDEN.local</address><parameter name="serial_no" value="HIDDEN"/>'
            '<parameter address="42"/></connection>')
        self.data[f"s/{uid(8)}.drive"] = "<StructuredTextModel><Text>Bad := 1;</Text></StructuredTextModel>"
        self.assertEqual(self.run_query("config", uid(6))["status"], "ambiguous")
        direct = self.run_query("config", f"s/{uid(6)}.param", "--field", "index")
        self.assertEqual(direct["coverage"]["opened"], 1)
        self.assertEqual(direct["matches"][0]["data"]["attributes"], {"index": "7", "value": "42"})
        obj = self.run_query("get", "Job", "--ext", "param", "--field", "index")
        self.assertEqual(obj["matches"][0]["data"], direct["matches"][0]["data"])
        masked = self.run_query("get", "Job", "--ext", "driveConn")
        self.assertNotIn("HIDDEN", json.dumps(masked))
        self.assertEqual(masked["status"], "partial")
        self.assertIn("[redacted]", json.dumps(masked))
        self.assertEqual(masked["matches"][-1]["data"]["attributes"]["address"], "42")
        self.assertEqual(self.run_query("config", f"{uid(8)}.drive")["status"], "unsupported")
        self.assertEqual(self.run_query("get", "Other", "--part", "body")["status"], "partial")
        self.assertEqual(self.run_query("dat", f"{uid(6)}.param")["status"], "not_found")

    def test_config_and_dat(self):
        result = self.run_query("get", "Tasks", "--ext", "xml")
        self.assertIn("SequenceNumber", json.dumps(result))
        self.assertEqual(result["coverage"]["opened"], 2)
        result = self.run_query("dat", uid(6))
        self.assertIn("BitOffset", json.dumps(result))
        self.assertEqual(result["coverage"]["opened"], 1)
        result = self.run_query("dat", "a1b2c3d4")
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("nrbf", json.dumps(result).lower())
        result = self.run_query("get", "Secret")
        self.assertEqual(result["status"], "encrypted")
        self.assertNotIn("protected-text", json.dumps(result))
        self.assertEqual(result["evidence"][0]["protection"], "sysmac_data")

    def test_nrbf_fields_scope_status_and_provenance(self):
        from test_omron_nrbf import START, END, cls, i32, string

        key = f"s/{uid(6)}.dat"
        raw = START + cls(1, ["Rate", "AuthToken"], bytes([0, 1, 8]), i32(-12) + string(2, "HIDDEN")) + END
        self.data[key] = raw
        structure = self.run_query("dat", key, "--full")
        self.assertEqual(structure["status"], "complete")
        self.assertEqual(structure["evidence"][0]["nrbf"]["object_count"], 2)
        self.assertTrue(all("value" not in m["data"] for m in structure["matches"]))
        self.assertNotIn("HIDDEN", json.dumps(structure))
        for command in (("get", "Job", "--ext", "dat"), ("dat", key)):
            out = self.run_query(*command, "--field", "rate")
            self.assertEqual(out["status"], "complete")
            self.assertEqual(out["coverage"]["opened"], 1 if command[0] == "dat" else 2)
            self.assertEqual([s["data"]["value"] for s in out["matches"]], [-12])
            self.assertNotIn("HIDDEN", json.dumps(out))
            self.assertEqual(self.run_query(*command, "--field", "signature")["status"], "not_found")
            redacted = self.run_query(*command, "--field", "token")
            self.assertEqual(redacted["status"], "partial")
            self.assertNotIn("HIDDEN", json.dumps(redacted))
            self.assertTrue(redacted["matches"][0]["data"]["redacted"])
        self.data[key] += b"HIDDEN"
        partial = self.run_query("dat", key, "--field", "NoMatch")
        self.assertEqual((partial["status"], partial["matches"]), ("partial", []))
        self.assertNotIn("HIDDEN", json.dumps(partial))
        self.assertEqual(partial["evidence"][0]["nrbf"]["unparsed_bytes"], 6)
        self.data[key] = raw[:-1]
        failed = self.run_query("dat", key, "--field", "Rate")
        self.assertEqual((failed["status"], failed["matches"]), ("unsupported", []))
        self.assertNotIn("HIDDEN", json.dumps(failed))
        self.data[f"s/{uid(3)}.xml"] = raw
        self.assertEqual(self.run_query("text", "Rate", "--scope", uid(3))["status"], "unsupported")

    def test_role_reference_conflict(self):
        self.data["s/core.oem"] = self.data["s/core.oem"].replace('name="声明"', f'name="声明" SourcePath="{uid(3)}.xml"')
        result = self.run_query("get", "Main", "--part", "variables")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["coverage"]["opened"], 1)

    def test_member_error_is_not_negative_evidence(self):
        self.data["s/bad.oem"] = "<sysmac/>"
        self.assertEqual(self.run_query("find", "Main")["status"], "ambiguous")
        self.assertEqual(self.run_query("find", "Main", "--oem", "s/core.oem")["status"], "complete")
        self.data["../bad.xml"] = "x"
        self.assertEqual(self.run_query("members")["status"], "error")

    def test_selected_oem_cannot_borrow_members_from_other_projects(self):
        self.data["b/other.oem"] = self.data["s/core.oem"]
        self.data[f"b/{uid(3)}.xml"] = self.data.pop(f"s/{uid(3)}.xml")
        result = self.run_query("get", uid(3), "--oem", "s/core.oem")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["coverage"]["opened"], 1)
        result = self.run_query("get", uid(3), "--oem", "b/other.oem")
        self.assertEqual(result["status"], "complete")

    def test_missing_body_cannot_be_replaced_with_nested_pou(self):
        self.data["s/core.oem"] = self.data["s/core.oem"].replace(
            'type="PouBody" name="Missing"', 'type="FunctionBlock" name="Inner"')
        self.assertEqual(self.run_query("get", "Other", "--part", "body")["status"], "partial")
        self.assertEqual(self.run_query("text", "missing", "--scope", "Other")["status"], "partial")

    def test_name_query_and_xml_field_boundaries(self):
        result = self.run_query("find", "Main")
        self.assertEqual([e["name"] for e in result["matches"]], ["Main"])
        self.assertEqual(result["matches"][0]["identity"], self.run_query("get", "Main", "--part", "body")["identity"])
        result = self.run_query("find", "Cycle")
        self.assertEqual(result["status"], "ambiguous")
        result = self.run_query("get", "Tasks", "--ext", "xml", "--field", "SequenceNumber")
        self.assertEqual(len(result["matches"]), 1)

    def test_conflicting_wrapped_reference(self):
        self.data["s/core.oem"] = self.data["s/core.oem"].replace(
            'type="Variables"/>', f'type="Variables"><Members><Member FilePath="{uid(4)}.xml"/></Members></Entity>')
        result = self.run_query("get", "Main", "--part", "variables")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["coverage"]["opened"], 1)
        self.assertCountEqual(result["coverage"]["skipped"][0]["candidates"]["members"],
                              [f"s/{uid(2)}.xml", f"s/{uid(4)}.xml"])

    def test_only_preview_is_clipped(self):
        result = self.run_query("get", uid(4), "--chars", "20")
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["matches"][0]["data"]["truncated"])
        self.assertTrue(result["matches"][0]["data_truncated"])
        self.assertEqual(result["matches"][0]["segment"], 1)
        self.assertTrue(result["matches"][0]["location"].startswith("segment[1] chars["))
        result = self.run_query("get", uid(4), "--offset", "1")
        self.assertEqual(result["matches"][0]["segment"], 2)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["coverage"]["has_more"])
        self.assertEqual(result["coverage"]["truncated_records"], 0)

    def test_st_limit_counts_decoded_text_and_supports_exact_retry(self):
        for size in (2980, 3000, 44164, 500001):
            with self.subTest(size=size):
                st = ("x := '中文'; // \"comment\"\n" * 25001)[:size]
                self.data[f"s/{uid(3)}.xml"] = f"<StructuredTextModel><Text>{st}</Text></StructuredTextModel>"
                result = self.run_query("get", uid(3))
                data = result["matches"][0]["data"]
                cov = result["coverage"]
                self.assertEqual(data["text"], st[:3000])
                self.assertEqual(data["truncated"], size > 3000)
                self.assertEqual(data["total_characters"], size)
                self.assertEqual(data["returned_characters"], min(3000, size))
                self.assertEqual(cov["truncated_records"], int(size > 3000))
                self.assertFalse(cov["has_more"])
                if size <= 3000:
                    self.assertEqual(result["status"], "complete")
                    continue
                self.assertEqual(result["status"], "partial")
                self.assertEqual(cov["issues"]["truncated"], 1)
                if size > 500000:
                    self.assertIsNone(data["recommended_chars"])
                    self.assertIn("500000", data["hint"])
                else:
                    self.assertEqual(data["recommended_chars"], size)
                    retry = self.run_query("get", uid(3), "--chars", str(size))
                    self.assertEqual(retry["status"], "complete")
                    self.assertEqual(retry["matches"][0]["data"]["text"], st)

    def test_pagination_and_record_clipping_are_independent(self):
        first = self.run_query("get", "Main", "--part", "both", "--limit", "1", "--chars", "5")
        self.assertTrue(first["coverage"]["has_more"])
        self.assertEqual(first["coverage"]["next_offset"], 1)
        self.assertEqual(first["coverage"]["truncated_records"], 1)
        self.assertIn("preview", first["matches"][0]["data"])
        self.assertNotIn("text", first["matches"][0]["data"])
        last = self.run_query("get", "Main", "--part", "both", "--offset", "1")
        self.assertIsNone(last["coverage"]["next_offset"])
        self.assertFalse(last["coverage"]["has_more"])
        self.assertEqual(last["coverage"]["issues"], {})
        self.assertEqual(last["coverage"]["truncated_records"], 0)

    def test_search_reports_mixed_hits_and_ladder_fields(self):
        self.data[f"s/{uid(3)}.xml"] = (
            "<StructuredTextModel><Text>xSample := 'xSample'; // xSample</Text></StructuredTextModel>")
        result = self.run_query("text", "xSample", "--scope", "Main", "--whole-word")
        rows = [r["data"] for r in result["matches"]]
        self.assertEqual([h["kind"] for h in rows[0]["occurrences"]], ["code", "string", "comment"])
        self.assertEqual(rows[1]["occurrences"][0]["kind"], "field")
        self.assertEqual(rows[2]["occurrences"][0]["kind"], "code")

    def test_occurrence_limit_is_independent_of_text_length_and_paging(self):
        line = "x " * 1025
        self.data[f"s/{uid(3)}.xml"] = f"<StructuredTextModel><Text>{line}</Text></StructuredTextModel>"
        result = self.run_query("text", "x", "--scope", uid(3), "--whole-word")
        row = result["matches"][0]["data"]
        self.assertEqual(row["text"], line)
        self.assertFalse(row["truncated"])
        self.assertEqual(len(row["occurrences"]), 1024)
        self.assertTrue(row["occurrences_truncated"])
        self.assertEqual(result["status"], "partial")
        coverage = result["coverage"]
        self.assertTrue(coverage["truncated"])
        self.assertEqual(coverage["truncated_records"], 0)
        self.assertFalse(coverage["has_more"])
        self.assertTrue(coverage["skipped"])
