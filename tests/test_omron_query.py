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

    def test_invalid_query_options_fail_before_opening_project(self):
        for args in (("var", "--scope", "Main"), ("text", "--all"), ("find",),
                     ("find", "--type", " "), ("find", "Main", "--whole-word"), ("list", "--whole-word"),
                     ("find", "Main", "--scope-type", "Program"), ("batch", "--chars", "3000"),
                     ("var", "x", "--scope", "Main", "--scope-type", " ")):
            with self.subTest(args=args):
                run = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.archive), *args],
                                     capture_output=True)
                self.assertEqual(run.returncode, 2)
                self.assertFalse(run.stdout)
                self.assertTrue(run.stderr)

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
        self.assertIn("sketch", result["matches"][0]["data"])
        self.assertEqual(self.run_query("ladder", uid(4), "--segment", "99")["status"], "not_found")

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

    def test_only_preview_is_clipped(self):
        result = self.run_query("get", uid(4), "--chars", "20")
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["matches"][0]["data"]["truncated"])
        result = self.run_query("get", uid(4), "--offset", "1")
        self.assertEqual(result["matches"][0]["data"]["segment"], 2)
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
