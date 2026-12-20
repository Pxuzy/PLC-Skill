"""Build one self-contained ZIP per PLC skill with the Python standard library."""

import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from project_policy import content_errors, path_errors


SKILLS = ROOT / "skills"
DIST = ROOT / "dist"
RUNTIME_DIRS = {"assets", "references", "scripts", "templates"}
LOCAL_PATH = re.compile(r"(?i)(?:\b[a-z]:[\\/]|~/|%userprofile%|\$HOME/|/(?:home|users|mnt|tmp)/)")


def check_member(name: str, data: bytes) -> None:
    errors = path_errors(name) + content_errors(data)
    if errors or LOCAL_PATH.search(data.decode("utf-8")):
        raise ValueError("Private or machine-specific content detected in skill")


def package(skill: Path) -> None:
    if skill.resolve() != skill or skill.parent != SKILLS:
        raise ValueError("Unexpected skill path")

    target = DIST / f"{skill.name}.zip"
    # Create the ZIP in its destination so it inherits the directory's Windows ACL.
    with NamedTemporaryFile(dir=DIST, suffix=".tmp", delete=False) as tmp:
        archive = Path(tmp.name)
    try:
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as output:
            for path in sorted(skill.rglob("*")):
                parts = path.relative_to(skill).parts
                if any(part.startswith(".") or part == "__pycache__" for part in parts):
                    continue
                if path.resolve() != path:
                    raise ValueError(f"Unexpected linked file or directory: {path}")
                if path.is_dir() or path.suffix in {".pyc", ".pyo"}:
                    continue
                if len(parts) == 1:
                    if path.name not in {"SKILL.md", "LICENSE"}:
                        raise ValueError("Unexpected top-level skill file")
                elif parts[0] not in RUNTIME_DIRS or path.suffix not in {".md", ".py", ".txt", ".json"}:
                    raise ValueError("Unexpected runtime asset")
                name = path.relative_to(SKILLS).as_posix()
                data = path.read_bytes()
                check_member(name, data)
                if path == skill / "SKILL.md":
                    header = data.decode("utf-8").splitlines()[:5]
                    if (len(header) < 4 or header[:2] != ["---", f"name: {skill.name}"]
                            or not re.fullmatch(r"description: \S.*", header[2])
                            or (header[3] != "---" and header[3:] != ["license: MIT", "---"])):
                        raise ValueError("Use name and description with optional license: MIT in SKILL.md")
                # Fixed ZIP metadata keeps the build machine's timestamps and permissions private.
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                output.writestr(entry, data, compress_type=ZIP_DEFLATED)
        with ZipFile(archive) as check:
            required = {f"{skill.name}/SKILL.md", f"{skill.name}/LICENSE"}
            if check.testzip() is not None or not required.issubset(check.namelist()):
                raise ValueError(f"Invalid ZIP: {target.name}")
            count = len(check.namelist())
        archive.replace(target)
        print(f"{target.name} ({count} files)")
    finally:
        archive.unlink(missing_ok=True)


if __name__ == "__main__":
    DIST.mkdir(exist_ok=True)
    for entry in sorted(SKILLS.glob("*/SKILL.md")):
        package(entry.parent)
