"""Only synthetic offline fixtures. No real credentials or engineering application required."""

import getpass
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZipFile

from test_omron_query import SCRIPT, fixture, uid

sys.path.insert(0, str(SCRIPT.parent))

import smc2_index
from smc2_query import Query, arguments


class AccessTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "original.smc2"
        self.copy = self.path.with_name("authorized.smc2")
        self.data = fixture()
        self.pack(self.path, self.data)
        self.original = self.path.read_bytes()

    @staticmethod
    def pack(path, files):
        with ZipFile(path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)

    def cli(self, *args, stdin=b""):
        result = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT), str(self.path), *args],
                                input=stdin, capture_output=True, timeout=15)
        for item in (self.path.name, self.path.parent.name, self.copy.name, "DO_NOT_ECHO", "protected-text"):
            self.assertNotIn(item.encode(), result.stdout + result.stderr)
        self.assertEqual(self.original, self.path.read_bytes())
        return result

    def test_matching_authorized_copy_provenance_and_no_fallback_to_original(self):
        self.data[f"s/{uid(9)}.xml"] = "<StructuredTextModel><Text>Lamp := Start;</Text></StructuredTextModel>"
        self.pack(self.copy, self.data)
        original = json.loads(self.cli("get", "Secret", "--ask-zip-password").stdout)
        self.assertEqual(original["status"], "encrypted")
        for job in (("get", "Secret"), ("text", "Start", "--scope", "Secret")):
            out = json.loads(self.cli(*job, "--authorized-copy", str(self.copy)).stdout)
            self.assertEqual(out["status"], "complete")
            self.assertEqual(out["coverage"]["opened"], 3)
            self.assertEqual(out["source"]["kind"], "authorized_copy")
            self.assertEqual(out["source"]["content_equivalence"], "unverified")
            self.assertEqual(out["matches"][0]["data"]["text"], "Lamp := Start;")
        self.pack(self.copy, fixture())
        result = json.loads(self.cli("get", "Secret", "--authorized-copy", str(self.copy)).stdout)
        self.assertEqual(result["status"], "encrypted")
        self.assertFalse(result["coverage"]["result_complete"])
        self.assertFalse(result["matches"])

    def test_mismatched_tree_or_unreadable_copy_fails_before_returning_any_code(self):
        for old, new in ((uid(3), uid(9)), ("Main", "Other"), (uid(3), uid(99)), ("PouBody", "Variables")):
            self.data["s/core.oem"] = fixture()["s/core.oem"].replace(old, new)
            self.pack(self.copy, self.data)
            out = json.loads(self.cli("get", "Main", "--authorized-copy", str(self.copy)).stdout)
            self.assertEqual(out["status"], "error")
            self.assertFalse(out["matches"])
            self.assertEqual(out["coverage"]["skipped"][0]["code"], "copy_not_verified")
            self.assertEqual(out["coverage"]["issues"], {"error": 1})
            self.assertEqual(out["coverage"]["opened"], 2)
            self.assertEqual(out["coverage"]["read_bytes"],
                             len(fixture()["s/core.oem"].encode()) + len(self.data["s/core.oem"].encode()))
        self.copy.unlink()
        out = json.loads(self.cli("get", "Secret", "--authorized-copy", str(self.copy)).stdout)
        self.assertEqual(out["status"], "error")
        self.assertEqual(out["coverage"]["opened"], 0)
        self.assertEqual(out["coverage"]["read_bytes"], 0)

    def test_cli_rejects_raw_values_and_batch_refuses_external_paths_and_prompts(self):
        flag = "--ask-zip-password"
        for args in ((flag, "DO_NOT_ECHO"), (flag + "=" + "DO_NOT_ECHO",), ("--password", "DO_NOT_ECHO"),
                     ("--zip-password", "DO_NOT_ECHO"), ("--authorized-copy", str(self.copy), flag)):
            result = self.cli("get", "Main", *args)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["status"], "error")
            self.assertNotIn(b"DO_NOT_ECHO", result.stdout + result.stderr)
        jobs = [["get", "Secret", "--authorized-copy", str(self.copy)], ["list", flag], ["list"]]
        result = json.loads(self.cli("batch", stdin=json.dumps(jobs).encode()).stdout)
        self.assertEqual([r["status"] for r in result["results"]], ["error", "error", "complete"])

    def test_non_interactive_and_echoing_terminals_refused(self):
        with patch.object(sys.stdin, "isatty", return_value=False), patch.object(getpass, "getpass") as ask:
            with self.assertRaisesRegex(ValueError, "encrypted"):
                smc2_index._prompt_zip()
            ask.assert_not_called()
        def fallback(prompt):
            warnings.warn("no privacy", getpass.GetPassWarning)
            self.fail("unsafe fallback was not stopped")
        with patch.object(sys.stdin, "isatty", return_value=True):
            with patch.object(getpass, "getpass", side_effect=fallback):
                with self.assertRaisesRegex(ValueError, "encrypted"):
                    smc2_index._prompt_zip()
            with patch.object(getpass, "getpass", return_value=""):
                with self.assertRaisesRegex(ValueError, "encrypted"):
                    smc2_index._prompt_zip()

    def test_zip_prompt_is_lazy_and_failure_stops_retries(self):
        with patch.object(smc2_index, "_prompt_zip", return_value=b"DO_NOT_ECHO") as ask:
            args = arguments([str(self.path), "get", "Main", "--ask-zip-password"])
            with smc2_index.Project(self.path, ask_zip=True) as project:
                project.load_oem()
                ask.assert_not_called()
                for info in project._archive.infolist():
                    if info.filename.endswith(".xml"):
                        info.flag_bits |= 1
                with patch.object(project._archive, "open", side_effect=RuntimeError("DO_NOT_ECHO")) as op:
                    out = Query(args).run(project=project)
                    self.assertEqual(op.call_count, 1)
                self.assertEqual(ask.call_count, 1)
                self.assertEqual(out["status"], "encrypted")
                self.assertNotIn("DO_NOT_ECHO", json.dumps(out))
            self.assertIsNone(project._zip_key)
