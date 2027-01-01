"""Coverage-gap fixes: config payloads, raw text members, Device defaults.

Synthetic fixtures only; no real project data.
"""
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
        "s/core.oem": f"""<sysmac>
          <Entity id="{uid(1)}" type="Device" name="Ctrl" subtype="NJ501">
            <ChildEntities>
              <Entity id="{uid(2)}" type="TaskConfiguration" name="Tasks"/>
              <Entity id="{uid(3)}" type="MotionSettingEntity" name="Motion">
                <ChildEntities>
                  <Entity id="{uid(4)}" type="AxesRootEntity" name="Axes"/>
                </ChildEntities>
              </Entity>
              <Entity id="{uid(5)}" type="Group" name="TaskGroup">
                <ChildEntities>
                  <Entity id="{uid(6)}" type="NexTask" name="PrimaryTask"/>
                </ChildEntities>
              </Entity>
            </ChildEntities>
          </Entity>
        </sysmac>""",
        f"s/{uid(1)}.xml": "<data><ModelName>Ctrl</ModelName></data>",
        f"s/{uid(1)}.CommunicationSetting":
            "<data><StartupMode>Normal</StartupMode>"
            "<BrowseIpAddress>10.0.0.9</BrowseIpAddress></data>",
        f"s/{uid(6)}.xml":
            '<data><GeneralSettingsData TaskExecutionCondition="4000" '
            'ExecutionPriority="4"/></data>',
        f"s/{uid(6)}.param":
            '<parameters><parameter index="7" value="42"/></parameters>',
        "s/notes.log": "<Application><Version>1</Version></Application>",
        "s/book.BookmarkGroup": "<BookmarkGroup><Bookmarks/></BookmarkGroup>",
        "s/check.ValidationResults": "<ValidationResults><Ok>true</Ok></ValidationResults>",
        "s/app.manifest": '<Manifest><Solution solutionName="Demo"/></Manifest>',
        "s/dev.element": '<NXBusSlaveTerminal IONetworkID="demo"/>',
        "s/plain.txt": "hello\npassword=hunter2\nworld\n",
        "s/big.NexBuildResults": "<Results>" + "<Item>0123456789</Item>" * 400 + "</Results>",
        "s/StorageData/SysmacStudio.stsdb4": b"\tSTSdb 4.0\x00\x00",
        "s/users.UserManagerData": "<WorkspaceUserManagerGroup/>",
        f"s/{uid(1)}.zip": b"PK\x03\x04compiled",
    }


class CoverageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "demo.smc2"
        with ZipFile(self.archive, "w") as z:
            for key, value in fixture().items():
                z.writestr(key, value)

    def run_query(self, *args):
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.archive), *args],
                             capture_output=True, encoding="utf8")
        self.assertIn(run.returncode, (0, 2), run.stderr)
        return json.loads(run.stdout)

    def test_task_configuration_expands_to_nex_task_payload(self):
        out = self.run_query("get", uid(2))
        self.assertEqual(out["status"], "complete")
        self.assertIn("auto_expanded", out["coverage"])
        rows = [m for m in out["matches"] if m["format"] == "xml"]
        self.assertTrue(any(
            m["data"].get("attributes", {}).get("TaskExecutionCondition") == "4000"
            for m in rows))
        outline = out["evidence"][0]["structured_text"]
        self.assertIn("TaskExecutionCondition=4000", outline)

    def test_empty_motion_setting_is_empty_container_with_children(self):
        out = self.run_query("get", uid(3))
        self.assertEqual(out["status"], "empty")
        match, = out["matches"]
        self.assertEqual(match["format"], "container")
        self.assertEqual(match["data"]["children"][0]["type"], "AxesRootEntity")
        self.assertIn("next_steps", out)

    def test_device_defaults_to_xml_and_suggests_other_member(self):
        out = self.run_query("get", uid(1))
        self.assertEqual(out["status"], "complete")
        self.assertIn("auto_expanded", out["coverage"])
        commands = [s["command"] for s in out["next_steps"]]
        self.assertTrue(any("--ext communicationsetting" in c for c in commands))
        other = self.run_query("get", uid(1), "--ext", "communicationsetting")
        self.assertEqual(other["status"], "partial")  # IP masked, honestly flagged
        self.assertNotIn("10.0.0.9", json.dumps(other))

    def test_raw_text_members_structured_and_original(self):
        for term, needle in (("notes.log", "Version"), ("BookmarkGroup", "BookmarkGroup"),
                             ("ValidationResults", "Ok"), ("manifest", "solutionName=Demo"),
                             ("element", "NXBusSlaveTerminal")):
            out = self.run_query("raw", term)
            self.assertEqual(out["status"], "complete", term)
            data = out["matches"][0]["data"]
            self.assertIn(needle, data["structured_text"])
            self.assertIn("<", data["text"])
            self.assertFalse(data["truncated"])

    def test_raw_plain_text_masks_sensitive_and_paginates(self):
        out = self.run_query("raw", "plain.txt")
        self.assertNotIn("hunter2", json.dumps(out))
        big = self.run_query("raw", "NexBuildResults")
        self.assertEqual(big["status"], "partial")
        self.assertIn("pagination", big["partial_reasons"])
        self.assertEqual(big["coverage"]["next_offset"], 3000)
        page2 = self.run_query("raw", "NexBuildResults", "--offset", "3000")
        self.assertEqual(page2["matches"][0]["data"]["offset"], 3000)

    def test_raw_binary_and_credential_members_not_parsed(self):
        for term, code in (("stsdb4", "private_format"),
                           ("UserManagerData", "credential_data"),
                           (".zip", "compiled_artifact")):
            out = self.run_query("raw", term)
            self.assertEqual(out["status"], "unsupported", term)
            self.assertIn(code, out["partial_reasons"])

    def test_raw_ambiguous_candidates_carry_next_command(self):
        out = self.run_query("raw", "s/")
        self.assertEqual(out["status"], "ambiguous")
        self.assertTrue(all("next_command" in m for m in out["matches"]))

    def test_param_synthetic_path(self):
        # .param has no real-sample coverage yet; synthetic fixture only.
        out = self.run_query("config", f"{uid(6)}.param", "--field", "index")
        self.assertEqual(out["status"], "complete")
        self.assertEqual(out["matches"][0]["data"]["attributes"],
                         {"index": "7", "value": "42"})
        self.assertIn("index=7", out["evidence"][0]["structured_text"])


if __name__ == "__main__":
    unittest.main()
