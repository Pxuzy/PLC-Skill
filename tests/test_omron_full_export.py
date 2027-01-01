"""One-command structured full export. Synthetic fixtures only."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

SCRIPT = (Path(__file__).resolve().parents[1]
          / "skills/plc-omron-code-locator/scripts/smc2_query.py")


def uid(n):
    return str(UUID(int=n))


def fixture():
    ladder = json.dumps({
        "CLs": [{"__type": "LD", "Var": "Start", "X": 0, "Y": 0},
                {"__type": "ST", "Var": "Run", "X": 1, "Y": 0}],
        "VLs": [], "LRI": 2, "RRI": 3})
    big_rows = "".join(f'<Item index="{i}" value="v{i}"/>' for i in range(6000))
    return {
        "s/core.oem": f"""<sysmac>
          <Entity id="{uid(1)}" type="Device" name="Ctrl">
            <ChildEntities>
              <Entity id="{uid(2)}" type="NexTask" name="PrimaryTask"/>
              <Entity id="{uid(3)}" type="DataType" name="Recipe"/>
              <Entity id="{uid(4)}" type="EventTable" name="Events"/>
              <Entity id="{uid(5)}" type="FunctionBlock" name="FB/Demo:One">
                <ChildEntities>
                  <Entity id="{uid(6)}" type="Variables" name="Variables"/>
                  <Entity id="{uid(7)}" type="PouBody" name="Body"/>
                </ChildEntities>
              </Entity>
              <Entity id="{uid(8)}" type="FunctionBlock" name="FB/Demo:One">
                <ChildEntities>
                  <Entity id="{uid(9)}" type="Variables" name="Variables"/>
                  <Entity id="{uid(10)}" type="PouBody" name="Body"/>
                </ChildEntities>
              </Entity>
              <Entity id="{uid(11)}" type="Program" name="Main">
                <ChildEntities>
                  <Entity id="{uid(12)}" type="Variables" name="Variables"/>
                  <Entity id="{uid(13)}" type="PouBody" name="Body"/>
                </ChildEntities>
              </Entity>
            </ChildEntities>
          </Entity>
        </sysmac>""",
        f"s/{uid(2)}.xml": '<data><GeneralSettingsData TaskExecutionCondition="4000"/></data>',
        f"s/{uid(3)}.xml": "<data><Member name=\"Speed\" type=\"INT\"/></data>",
        f"s/{uid(4)}.xml": f"<data>{big_rows}</data>",
        f"s/{uid(6)}.xml": "[SLWD version=1.0]\n+GN=VAR_INPUT\n++D=BOOL\tN=xStart\n",
        f"s/{uid(7)}.xml": ("<StructuredTextModel><Text>"
                            "xDone := xStart;</Text></StructuredTextModel>"),
        f"s/{uid(9)}.xml": "[SLWD version=1.0]\n+GN=VAR\n++D=INT\tN=Step\n",
        f"s/{uid(10)}.xml": ("<StructuredTextModel><EncryptedFile>"
                             "<EncryptionLock>lock</EncryptionLock>"
                             "<Body>secret-body</Body>"
                             "<Checksum>sum</Checksum></EncryptedFile>"
                             "</StructuredTextModel>"),
        f"s/{uid(12)}.xml": "[SLWD version=1.0]\n+GN=VAR\n++D=BOOL\tN=Start\n",
        f"s/{uid(13)}.xml": ladder,
        "s/notes.log": "<Application><Version>1</Version></Application>",
        "s/plain.txt": "hello\npassword=hunter2\nworld\n",
        "s/StorageData/SysmacStudio.stsdb4": b"\tSTSdb 4.0\x00\x00",
        "s/users.UserManagerData": "<WorkspaceUserManagerGroup/>",
        f"s/{uid(1)}.zip": b"PK\x03\x04compiled",
    }


class FullExportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "demo.smc2"
        with ZipFile(self.archive, "w") as z:
            for key, value in fixture().items():
                z.writestr(key, value)
        self.out = self.root / "export"

    def run_cli(self, *args, code=None, stdin=b""):
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT),
             str(self.archive), *args],
            input=stdin, capture_output=True, timeout=30)
        self.assertFalse(proc.stderr, proc.stderr)
        if code is not None:
            self.assertEqual(proc.returncode, code, proc.stdout)
        return proc.returncode, json.loads(proc.stdout)

    def export(self):
        code, receipt = self.run_cli("export-all", str(self.out))
        self.assertEqual(code, 2)  # encrypted/not-parsed gaps -> partial
        self.assertTrue(receipt["exported"])
        return receipt

    def test_full_export_layout_manifest_and_accounting(self):
        receipt = self.export()
        manifest = json.loads((self.out / "manifest.json").read_text("utf8"))
        files = [p for p in self.out.rglob("*") if p.is_file()]
        self.assertEqual(receipt["counts"]["files"], len(files))
        self.assertEqual(manifest["counts"]["files"], len(files))
        self.assertTrue(all(p.stat().st_size <= 450_000 for p in files))
        # Every member exactly once in the accounting table.
        index = manifest["member_index"]
        if isinstance(index, dict):
            rows = []
            for part in index["split_into"]:
                rows += json.loads((self.out / part).read_text("utf8"))["chunk"]
            index = rows
        self.assertEqual({row["member"] for row in index}, set(fixture()))
        self.assertEqual(len(index), len(fixture()))
        for row in index:
            if row["exported_to"]:
                self.assertTrue((self.out / row["exported_to"]).exists(), row)
        codes = {gap["code"] for gap in manifest["gaps"]}
        self.assertTrue({"encrypted", "compiled_artifact", "private_format",
                         "credential_data"} <= codes)
        # Duplicate/special-char POU names get distinct safe files.
        pou_files = sorted((self.out / "pou").glob("*.json"))
        self.assertEqual(len(pou_files), 3)
        bodies = []
        for path in pou_files:
            doc = json.loads(path.read_text("utf8"))
            bodies += [b["format"] for b in doc["bodies"]]
        self.assertEqual(sorted(bodies), ["encrypted", "ladder", "st"])
        # Ladder logic and ST text survive; encrypted body text does not.
        blob = b"".join(p.read_bytes() for p in files)
        self.assertIn(b"xDone := xStart;", blob)
        self.assertIn(b"Run :=", blob)
        self.assertNotIn(b"secret-body", blob)
        self.assertNotIn(b"hunter2", blob)
        # Config categories land in config/, text members in members/.
        self.assertTrue((self.out / "config/NexTask.json").exists())
        self.assertTrue((self.out / "config/DataType.json").exists())
        self.assertTrue(list((self.out / "members").glob("*.log--*.json")))
        self.assertTrue((self.out / "entities.json").exists())
        self.assertTrue((self.out / "README.md").exists())

    def test_refuses_existing_dir_and_git_repo(self):
        self.out.mkdir()
        code, receipt = self.run_cli("export-all", str(self.out), code=2)
        self.assertFalse(receipt["exported"])
        self.assertEqual(receipt["code"], "export_refused")
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        code, receipt = self.run_cli("export-all", str(repo / "export"), code=2)
        self.assertFalse(receipt["exported"])
        self.assertFalse((repo / "export").exists())
        bare = self.root / "bare.git"
        (bare / "objects").mkdir(parents=True)
        (bare / "refs").mkdir()
        (bare / "HEAD").write_text("ref: refs/heads/main\n")
        code, receipt = self.run_cli("export-all", str(bare / "export"), code=2)
        self.assertFalse(receipt["exported"])

    def test_parameter_validation_and_batch_refusal(self):
        for args in (("export-all",), ("export-all", "a", "b"),
                     ("export-all", "x", "--type", "Program"),
                     ("export-all", "x", "--full")):
            code, receipt = self.run_cli(*args, code=2)
            self.assertEqual(receipt["status"], "error", args)
        code, receipt = self.run_cli(
            "batch", code=2,
            stdin=json.dumps([["export-all", str(self.out)]]).encode())
        self.assertEqual(receipt["results"][0]["status"], "error")
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
