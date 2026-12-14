"""Build one self-contained ZIP per PLC skill with the Python standard library."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
DIST = ROOT / "dist"


def package(skill: Path) -> None:
    if skill.resolve() != skill:
        raise ValueError(f"Unexpected skill path: {skill}")
    header = (skill / "SKILL.md").read_text(encoding="utf-8").split("---", 2)
    if len(header) != 3 or header[0] or f"name: {skill.name}" not in header[1].splitlines():
        raise ValueError(f"Check skill name and frontmatter: {skill.name}")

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
                if path.name != "LICENSE" and path.suffix not in {".md", ".py", ".txt", ".json", ".yaml"}:
                    raise ValueError(f"Review before including in the package: {path}")
                output.write(path, path.relative_to(SKILLS).as_posix())
        with ZipFile(archive) as check:
            if check.testzip() is not None or f"{skill.name}/SKILL.md" not in check.namelist():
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
