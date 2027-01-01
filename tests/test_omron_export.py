"""Exercise single-FB ST delivery through the installed skill's normal entry point."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_omron_query import SCRIPT, uid

sys.path.insert(0, str(SCRIPT.parent))
from smc2_query import Query, arguments


OEM = "core.oem"
TABLE = uid(2) + ".xml"
BODY = uid(3) + ".xml"
LOGIC = "  // 中文 &lt;\r\nxDone := xStart;\r  "


class ExportST(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "sample.smc2"
        self.target = self.root / "新文件.st"
        self.files = {
            OEM: f"""<root><Entity type="FunctionBlock" id="{uid(1)}" name="FB_示例">
                <Entity type="Variables" id="{uid(2)}"/>
                <Entity type="PouBody" id="{uid(3)}"/>
                </Entity><Entity type="Program" name="FB_示例" id="{uid(4)}"/></root>""",
            TABLE: ("[SLWD version=1.0]\r\n+GN=VAR_INPUT\tGVT=EdgeInputOutputGroup\r\n"
                    "++D=BOOL\tN=xStart\tOrd=0\tCom=启动$t信号\r\n"
                    "++D=BOOL\tN=xDone\tG=VAR_OUTPUT\tAT=%Q0.00\r\n"
                    "++D=ARRAY[0..2] OF INT\tN=值\tG=VAR_IN_OUT\r\n"
                    "+GN=VAR\r\n++D=INT\tN=Step\tIV=0\tR=1\r\n"
                    "++D=STRING[16]\tN=Label\tConst=1\tIV='x;//'\r\n"
                    "+GN=VAR_EXTERNAL\r\n++D=INT\tN=外部"),
            BODY: ("<StructuredTextModel><Text>  // 中文 &amp;lt;&#xD;\n"
                   "xDone := xStart;&#xD;  </Text></StructuredTextModel>"),
        }
        self.job = ["get", "FB_示例", "--export-st", str(self.target)]
        self.bundle = self.root / "新文件.source.zip"
        self.auto = [*self.job, "--fallback-raw", str(self.bundle)]

    def pack(self, path=None):
        with ZipFile(path or self.project, "w") as archive:
            for name, content in self.files.items():
                archive.writestr(name, content)

    def run_cli(self, *args, code=0, stdin=b"", project=None):
        before = self.project.read_bytes()
        proc = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
                               str(project or self.project), *args], cwd=self.root,
                              input=stdin, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertFalse(proc.stderr)
        self.assertEqual(before, self.project.read_bytes())
        self.assertLess(len(proc.stdout), 1024)
        for word in ("xDone", "xStart", "FB_示例", self.root.name, self.target.name, self.bundle.name,
                     "protected-text", "UnknownVendor"):
            self.assertNotIn(word.encode(), proc.stdout)
        return json.loads(proc.stdout)

    def test_reconstructs_one_fb_without_rewriting_body_or_leaking_json(self):
        self.pack()
        summary = self.run_cli(*self.job)
        self.assertEqual(summary["status"], "complete")
        self.assertTrue(summary["exported"] and summary["verified"])
        self.assertEqual(summary["variables"], 6)
        self.assertEqual(summary["groups"], {"VAR_INPUT": 1, "VAR_OUTPUT": 1, "VAR_IN_OUT": 1,
                                             "VAR": 2, "VAR_EXTERNAL": 1})
        self.assertEqual(summary["body_characters"], len(LOGIC))
        raw = self.target.read_bytes()
        self.assertEqual(summary["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(raw, (
            "FUNCTION_BLOCK FB_示例\n\n"
            "VAR_INPUT\n    xStart : BOOL; // 启动 信号 [SLWD Ord=0]\nEND_VAR\n\n"
            "VAR_OUTPUT\n    xDone AT %Q0.00 : BOOL;\nEND_VAR\n\n"
            "VAR_IN_OUT\n    值 : ARRAY[0..2] OF INT;\nEND_VAR\n\n"
            "VAR\n    Step : INT := 0; // [SLWD R=1]\nEND_VAR\n\n"
            "VAR CONSTANT\n    Label : STRING[16] := 'x;//';\nEND_VAR\n\n"
            "VAR_EXTERNAL\n    外部 : INT;\nEND_VAR\n\n"
            + LOGIC + "\nEND_FUNCTION_BLOCK\n").encode())
        self.assertEqual(set(self.root.iterdir()), {self.target, self.project})

    def test_full_request_is_automatic_and_receipt_is_bounded(self):
        self.files[TABLE] = "[SLWD]\n+GN=VAR\n" + "\n".join(
            f"++D=BOOL\tN=x{i}" for i in range(158))
        body = ("x1 := x0;\n" * 4024)[:40231]
        self.files[BODY] = f"<StructuredTextModel><Text>{body}</Text></StructuredTextModel>"
        self.pack()
        summary = self.run_cli(*self.job)
        self.assertEqual((summary["variables"], summary["body_characters"]), (158, 40231))
        raw = self.target.read_bytes()
        self.assertEqual(raw.count(b" : BOOL;"), 158)
        self.assertTrue(raw.endswith((body + "\nEND_FUNCTION_BLOCK\n").encode()))
        self.assertNotIn("matches", summary)
        other = self.root / "second.st"
        repeated = self.run_cli("get", uid(1), "--type", "FunctionBlock", "--part", "both",
                                "--export-st", str(other))
        self.assertEqual(repeated, summary)
        self.assertEqual(other.read_bytes(), raw)

    def test_multiline_comment_and_stored_attributes_stay_in_comments(self):
        self.files[TABLE] = ("[SLWD]\n+GN=VAR_INPUT\n++D=BOOL\tN=xStart\tCom=启动\n"
                             "END_VAR$t说明\tIV=TRUE\tRO=1\tA=2\tNTP=3\n"
                             "++D=BOOL\tN=xDone\tG=VAR_OUTPUT")
        self.pack()
        self.run_cli(*self.job)
        self.assertIn("    xStart : BOOL := TRUE; // 启动 [SLWD RO=1 A=2 NTP=3]\n"
                      "    // END_VAR 说明\nEND_VAR", self.target.read_text(encoding="utf-8"))

    def test_ec_values_round_trip_in_single_line_comments(self):
        values = ['<ECS><EC EK="[0]" C="全部" /><EC EK="[1]" C="一号 &amp; 二号" /></ECS>',
                  '<ECS>\r\n<EC EK="[2]" C="路径\\$t // (* *)" />\u2028END_VAR;\n'
                  'xDone := TRUE;\u0085</ECS>', ""]
        self.files[TABLE] = ("[SLWD]\n+GN=VAR_INPUT\n++D=BOOL\tN=xStart\tCom=启动\tEC=" + values[0]
                             + "\n++D=BOOL\tN=xDone\tG=VAR_OUTPUT\tEC=" + values[1] + "\tIV=FALSE"
                             + "\n++D=INT\tN=Idx\tCom=说明\n继续\tEC=" + values[2])
        self.pack()
        result = self.run_cli(*self.job)
        self.assertTrue(result["verified"])
        raw = self.target.read_bytes()
        self.assertTrue(raw.endswith(("\n\n" + LOGIC + "\nEND_FUNCTION_BLOCK\n").encode()))
        prefix = raw.split(LOGIC.encode())[0].decode()
        marker = "    // [SLWD EC] "
        self.assertEqual([json.loads(s[len(marker):]) for s in prefix.splitlines()
                          if s.startswith(marker)], values)
        self.assertIn("xStart : BOOL; // 启动", prefix)
        self.assertIn("xDone : BOOL := FALSE;", prefix)
        self.assertNotIn("\nxDone := TRUE;", prefix)
        self.assertIn("    // 继续", prefix)
        self.assertEqual(set(self.root.iterdir()), {self.target, self.project})

    def test_auto_prefers_st_and_does_not_emit_extra_files(self):
        self.files[TABLE] += "\tEC=<ECS/>"
        self.pack()
        result = self.run_cli(*self.auto)
        self.assertEqual(result["format"], "st")
        self.assertIn(b'// [SLWD EC] "<ECS/>"', self.target.read_bytes())
        self.assertFalse(self.bundle.exists())

    def test_fallback_preserves_exact_table_bytes_and_decoded_body(self):
        table = self.files[TABLE].replace("+GN=VAR_INPUT", "_EN=Local\n+GN=VAR_INPUT")
        for index, (value, reason) in enumerate((
                (table + "\tUnknownVendor=附加值\r\n", "unsupported_attribute"),
                (table.replace("STRING[16]", "STRING(16)"), "unsupported_type"),
                (table + "\tAT=MC://_MC_AX[1]", "unsupported_address"))):
            with self.subTest(reason=reason):
                self.files[TABLE] = value.encode("utf-16" if index == 1 else "utf-8-sig")
                self.pack()
                strict = self.run_cli(*self.job, code=2)
                self.assertEqual(strict["code"], reason)
                self.assertFalse(self.target.exists() or self.bundle.exists())
                result = self.run_cli(*self.auto)
                self.assertEqual((result["format"], result["reason"]), ("source_zip", reason))
                self.assertTrue(result["verified"] and result["exported"])
                self.assertEqual(result["sha256"], hashlib.sha256(self.bundle.read_bytes()).hexdigest())
                self.assertEqual(result["body_characters"], len(LOGIC))
                self.assertEqual(set(self.root.iterdir()), {self.project, self.bundle})
                with ZipFile(self.bundle) as archive:
                    self.assertEqual(sorted(archive.namelist()), ["body.st", "manifest.json", "variables.slwd"])
                    self.assertEqual(archive.read("variables.slwd"), self.files[TABLE])
                    self.assertEqual(archive.read("body.st"), LOGIC.encode())
                    manifest = json.loads(archive.read("manifest.json"))
                    self.assertEqual(manifest["identity"]["id"], uid(1))
                    self.assertEqual(manifest["reason"], reason)
                    self.assertEqual(manifest["oem"], OEM)
                    body_info = manifest["files"]["body.st"]
                    self.assertEqual(body_info["member_sha256"], hashlib.sha256(self.files[BODY].encode()).hexdigest())
                    self.assertIn("/Text[1]", body_info["location"])
                    self.assertNotIn(self.root.name, json.dumps(manifest))
                    for name, member in (("variables.slwd", TABLE), ("body.st", BODY)):
                        info = manifest["files"][name]
                        self.assertEqual(info["member"], member)
                        self.assertEqual(info["sha256"], hashlib.sha256(archive.read(name)).hexdigest())
                self.bundle.unlink()

    def test_fallback_does_not_relax_source_checks_even_after_unknown_attribute(self):
        self.files[TABLE] = self.files[TABLE].replace("Ord=0", "UnknownVendor=1")
        original = dict(self.files)
        for key, value in (
            (OEM, original[OEM].replace('type="Program"', 'type="FunctionBlock"')),
            (BODY, None), (TABLE, None),
            (BODY, "<EncryptedFile>protected-text</EncryptedFile>"),
            (BODY, "<StructuredTextModel><Text>a;</Text><Text>b;</Text></StructuredTextModel>"),
            (BODY, "<StructuredTextModel><Text>" + "a" * 500001 + "</Text></StructuredTextModel>"),
            (TABLE, original[TABLE] + "\n++D=BOOL\tN=Xdone"),
            (TABLE, original[TABLE] + "\n++D=\tN=Broken"),
            (TABLE, original[TABLE] + "\tIV=1\n+ 2"),
            (TABLE, original[TABLE] + "\tIV=1\n 2"),
            (TABLE, original[TABLE] + "\tIV=1; xDone := TRUE"),
            (TABLE, original[TABLE] + "\tEC=x\tEC=y"),
            (TABLE, original[TABLE] + "\tG=Other"),
            (TABLE, original[TABLE].replace("D=INT", "D=INT; END_VAR")),
        ):
            with self.subTest(key=key, size=len(value or "")):
                self.files = dict(original)
                if value is None:
                    del self.files[key]
                else:
                    self.files[key] = value
                self.pack()
                self.assertFalse(self.run_cli(*self.auto, code=2)["exported"])
                self.assertEqual(list(self.root.iterdir()), [self.project])

    def test_fallback_uses_only_authorized_copy_bytes_and_provenance(self):
        copy = self.root / "copy.smc2"
        self.files[TABLE] += "\tUnknownVendor=copy"
        table = self.files[TABLE].encode()
        self.pack(copy)
        self.files[TABLE] += "not-the-copy"
        self.files[BODY] = "<EncryptedFile>protected-text</EncryptedFile>"
        self.pack()
        result = self.run_cli(*self.auto, "--authorized-copy", str(copy))
        self.assertEqual(result["source"]["kind"], "authorized_copy")
        with ZipFile(self.bundle) as archive:
            self.assertEqual(archive.read("variables.slwd"), table)
            self.assertEqual(json.loads(archive.read("manifest.json"))["source"], result["source"])

    def test_fallback_forbids_writes_in_batch_or_to_unsafe_destinations(self):
        self.files[TABLE] += "\tUnknownVendor=1"
        self.pack()
        for job in (self.auto[:-1] + ["bad.st"], ["get", "FB_示例", "--fallback-raw", "a.zip"],
                    self.auto + ["--export", "file.json"]):
            with self.assertRaises(SystemExit), patch("sys.stderr"):
                arguments([str(self.project), *job])
        batch = self.run_cli("batch", stdin=json.dumps([self.auto]).encode(), code=2)
        self.assertEqual(batch["results"][0]["status"], "error")
        for path in ("NUL.zip", "//host/share/raw.zip", "out.dat:raw.zip"):
            self.assertFalse(self.run_cli(*self.auto[:-1], path, code=2)["exported"])
        for path in (self.target, self.bundle):
            path.write_bytes(b"original")
            self.assertFalse(self.run_cli(*self.auto, code=2)["exported"])
            self.assertEqual(path.read_bytes(), b"original")
            self.assertEqual(set(self.root.iterdir()), {self.project, path})
            path.unlink()
        folder = self.root / "unpacked"
        folder.mkdir()
        for name, content in self.files.items():
            (folder / name).write_bytes(content.encode())
        inside = folder / self.bundle.name
        self.assertFalse(self.run_cli(*self.auto[:-1], str(inside), project=folder, code=2)["exported"])
        (folder / ".git").mkdir()
        self.assertFalse(self.run_cli(*self.auto[:-1], str(inside), code=2)["exported"])
        self.assertFalse(inside.exists() or self.target.exists())

    def test_bad_fallback_bytes_counts_or_readback_never_publish(self):
        from smc2_export import export_st

        self.files[TABLE] += "\tUnknownVendor=1"
        self.pack()
        args = arguments([str(self.project), *self.auto])
        q = Query(args)
        result = q.run()
        self.assertNotIn(self.bundle.name, json.dumps(result, ensure_ascii=False))
        with patch("smc2_export.os.link") as publish:
            self.assertFalse(export_st(args, result, raw_table=b"bad")["exported"])
            changed = q.raw_table.replace(b"BOOL", b"WORD", 1)  # Same length, different digest.
            self.assertFalse(export_st(args, result, raw_table=changed)["exported"])
            staging = NamedTemporaryFile(dir=self.root, delete=False)
            with patch("smc2_export.NamedTemporaryFile", return_value=staging), \
                    patch.object(staging, "read", return_value=b"damaged"):
                failed = export_st(args, result, raw_table=q.raw_table)
                self.assertIn("回读", failed["error"])
            owner = result["matches"][-1]["identity"]
            with patch.dict(owner, path="/unrelated/PouBody"):
                self.assertFalse(export_st(args, result, raw_table=q.raw_table)["exported"])
            result["coverage"]["returned"] += 1
            self.assertFalse(export_st(args, result, raw_table=q.raw_table)["exported"])
            publish.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.project])

    def test_st_publication_error_never_switches_to_zip(self):
        from smc2_export import export_st

        self.pack()
        args = arguments([str(self.project), *self.auto])
        query = Query(args)
        result = query.run()
        with patch("smc2_export.os.link", side_effect=OSError("cannot publish")) as publish:
            self.assertFalse(export_st(args, result, raw_table=query.raw_table)["exported"])
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[1], self.target.resolve())
        self.assertEqual(list(self.root.iterdir()), [self.project])

    def test_incomplete_ambiguous_and_unsupported_inputs_publish_nothing(self):
        original = dict(self.files)
        for key, value in (
            (OEM, original[OEM].replace('type="Program"', 'type="FunctionBlock"')),
            (OEM, original[OEM].replace("FB_示例", "Missing")),
            (OEM, original[OEM].replace("</Entity>", f'<Entity type="PouBody" id="{uid(5)}"/></Entity>')),
            (BODY, None), (TABLE, None), (TABLE, "[SLWD]\n+GN=VAR"),
            (BODY, "<EncryptedFile>protected-text</EncryptedFile>"),
            (BODY, '{"CLs":[]}'),
            (BODY, "<StructuredTextModel><Text>x:=0;</Text><Text>y:=1;</Text></StructuredTextModel>"),
            (BODY, "<StructuredTextModel><Text>" + "x" * 500001 + "</Text></StructuredTextModel>"),
            (TABLE, original[TABLE] + "\n+D=BOOL\tN=bad"),
            (TABLE, original[TABLE] + "\n++D=BOOL\tN=Xdone"),
            (TABLE, original[TABLE] + "\tUnknown=1"),
            (TABLE, original[TABLE] + "\tG=Other"),
            (TABLE, original[TABLE] + "\tIV=1; xDone := FALSE"),
            (TABLE, original[TABLE] + "\tCom=说明\tIV=1\n 2"),
            (TABLE, original[TABLE] + "\tIV=1\n+ 2"),
            (TABLE, original[TABLE] + "\tCom=first\n+ second"),
            (TABLE, original[TABLE] + "\tAT=MC://_MC_AX[1]"),
            (TABLE, original[TABLE].replace("D=INT", "D=INT; END_VAR")),
        ):
            with self.subTest(member=key, length=len(value or "")):
                self.files = dict(original)
                if value is None:
                    del self.files[key]
                else:
                    self.files[key] = value
                self.pack()
                out = self.run_cli(*self.job, code=2)
                self.assertFalse(out["exported"])
                self.assertEqual(out["status"], "error")
                self.assertTrue(out["error"])
                self.assertNotIn("matches", out)
                self.assertEqual(list(self.root.iterdir()), [self.project])

    def test_incomplete_receipts_name_the_code_specific_cause(self):
        original = dict(self.files)
        cases = []
        # Protected body: variables stay queryable and no raw bundle is expected.
        self.files[BODY] = "<EncryptedFile>protected-text</EncryptedFile>"
        self.pack()
        encrypted = self.run_cli(*self.auto, code=2)
        cases.append(encrypted)
        self.assertEqual(encrypted["code"], "encrypted")
        self.assertIn("正文受库保护", encrypted["error"])
        self.assertIn("变量声明可单独查询", encrypted["error"])
        self.assertIn("原文包不生成是预期结果", encrypted["error"])
        self.assertFalse(self.target.exists() or self.bundle.exists())
        variables = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
                                    str(self.project), "get", "FB_示例", "--type",
                                    "FunctionBlock", "--part", "variables"],
                                   capture_output=True, encoding="utf8")
        self.assertEqual(json.loads(variables.stdout)["status"], "complete")
        for key, value, code in (
                (OEM, original[OEM].replace('type="Program"', 'type="FunctionBlock"'), "ambiguous"),
                (OEM, original[OEM].replace("FB_示例", "Missing"), "not_found"),
                (BODY, None, "missing_member"),
                (TABLE, None, "missing_member")):
            with self.subTest(code=code, member=key):
                self.files = dict(original)
                if value is None:
                    del self.files[key]
                else:
                    self.files[key] = value
                self.pack()
                out = self.run_cli(*self.auto, code=2)
                cases.append(out)
                self.assertEqual(out["code"], code)
                self.assertFalse(out["exported"])
                self.assertEqual(list(self.root.iterdir()), [self.project])
        errors = [c["error"] for c in cases]
        self.assertEqual(len(set(errors)), len(errors) - 1)  # Two missing_member cases share a cause.

    def test_filters_paging_other_formats_and_batch_cannot_write_st(self):
        self.pack()
        for args in (["--part", "body"], ["--type", "Program"], ["--offset", "1"],
                     ["--limit", "1"], ["--chars", "10"], ["--export", "other.json"],
                     ["--field", "Text"], ["--ext", "xml"], ["--all"]):
            with self.subTest(args=args), self.assertRaises(SystemExit), patch("sys.stderr"):
                arguments([str(self.project), *self.job, *args])
        for cmd in (["find", "FB_示例"], ["get", "--all"], ["members"]):
            with self.subTest(cmd=cmd), self.assertRaises(SystemExit), patch("sys.stderr"):
                arguments([str(self.project), *cmd, "--export-st", str(self.target)])
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            arguments([str(self.project), *self.job[:-1], "wrong.json"])
        result = self.run_cli("batch", stdin=json.dumps([self.job]).encode(), code=2)
        self.assertEqual(result["results"][0]["status"], "error")
        self.assertEqual(list(self.root.iterdir()), [self.project])

    def test_new_local_target_only_and_no_renaming_existing_files(self):
        self.pack()
        self.target.write_bytes(b"original")
        self.assertFalse(self.run_cli(*self.job, code=2)["exported"])
        self.assertEqual(self.target.read_bytes(), b"original")
        for name in ("NUL.st", "copy.dat:other.st", "//host/share/out.st"):
            self.assertFalse(self.run_cli(*self.job[:-1], name, code=2)["exported"])
        folder = self.root / "unpacked"
        folder.mkdir()
        for name, content in self.files.items():
            (folder / name).write_bytes(content.encode())
        inside = folder / "copy.st"
        self.assertFalse(self.run_cli(*self.job[:-1], str(inside), project=folder, code=2)["exported"])
        self.assertFalse(inside.exists())
        self.assertEqual(set(self.root.iterdir()), {self.target, self.project, folder})
        (folder / ".git").mkdir()
        self.assertFalse(self.run_cli(*self.job[:-1], str(inside), code=2)["exported"])
        self.assertFalse(inside.exists())

    def test_authorized_copy_preserves_provenance_and_refuses_mismatch(self):
        copy = self.root / "readable.smc2"
        self.pack(copy)
        self.files[BODY] = "<EncryptedFile>protected-text</EncryptedFile>"
        self.pack()
        result = self.run_cli(*self.job, "--authorized-copy", str(copy))
        self.assertEqual(result["source"]["kind"], "authorized_copy")
        self.assertEqual(result["source"]["content_equivalence"], "unverified")
        self.assertIn(LOGIC.encode(), self.target.read_bytes())
        self.files[OEM] = self.files[OEM].replace("FB_示例", "Other")
        self.pack()
        second = self.root / "second.st"
        result = self.run_cli(*self.job[:-1], str(second), "--authorized-copy", str(copy), code=2)
        self.assertFalse(result["exported"] or second.exists())

    def test_rejects_inconsistent_metadata_and_failed_publication(self):
        from smc2_export import export_st

        self.pack()
        args = arguments([str(self.project), *self.job])
        for section, key, value in (("body", "total_characters", 39339), ("body", "truncated", True),
                                    ("body", "returned_characters", 1), ("coverage", "result_complete", False),
                                    ("coverage", "output_limited", True), ("table", "records", 1)):
            with self.subTest(key=key):
                result = Query(args).run()
                item = {"body": result["matches"][-1]["data"], "table": result["evidence"][0],
                        "coverage": result["coverage"]}[section]
                item[key] = value
                self.assertFalse(export_st(args, result)["exported"])
                self.assertFalse(self.target.exists())
        with patch("smc2_export.os.link", side_effect=OSError("cannot publish")):
            self.assertFalse(export_st(args, Query(args).run())["exported"])
        self.assertEqual(list(self.root.iterdir()), [self.project])

    def test_readback_mismatch_cleans_up_and_never_links(self):
        from smc2_export import export_st

        self.pack()
        args = arguments([str(self.project), *self.job])
        staging = NamedTemporaryFile(dir=self.root, delete=False)
        with patch("smc2_export.NamedTemporaryFile", return_value=staging), \
                patch.object(staging, "read", return_value=b"damaged"), \
                patch("smc2_export.os.link") as publish:
            result = export_st(args, Query(args).run())
            self.assertFalse(result["exported"])
            self.assertIn("回读", result["error"])
            publish.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.project])
