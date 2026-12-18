# -*- coding: utf-8 -*-
"""Package each ``skills/fin-*/`` into a standalone ``.zip``.

Output zips can be uploaded to claude.ai as Skills, extracted as a directory
for the Anthropic Agent SDK, or attached to a release.

**IMPORTANT**: a skill zip is a *contract*, not a self-contained program.
``SKILL.md`` tells the agent to run ``scripts/fin <subcommand> ...``, which
still needs the repository checkout (including ``scripts/fin`` and the
``.venv`` built from ``pyproject.toml``).

Usage::

    python tools/package_skills.py            # -> dist/skills/
    python tools/package_skills.py /tmp/out   # -> /tmp/out/

Validates first via ``tools/validate_skills.py``; aborts on any error.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path
from typing import List

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "skills"
DEFAULT_OUT = REPO_ROOT / "dist" / "skills"

SKIP_PREFIXES = ("_", ".")
SKIP_NAMES = {"__pycache__", "_dist"}
EXCLUDE_FILE_SUFFIXES = (".pyc",)


def _iter_skill_dirs(skills_root: Path) -> List[Path]:
    out: List[Path] = []
    for p in sorted(skills_root.iterdir()):
        if not p.is_dir():
            continue
        if p.name in SKIP_NAMES or p.name.startswith(SKIP_PREFIXES):
            continue
        if not (p / "SKILL.md").is_file():
            continue
        out.append(p)
    return out


def _zip_skill(skill_dir: Path, out_zip: Path) -> None:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(skill_dir.rglob("*")):
            if path.is_dir():
                continue
            if "__pycache__" in path.parts:
                continue
            if path.suffix in EXCLUDE_FILE_SUFFIXES:
                continue
            arcname = path.relative_to(skill_dir.parent)
            zf.write(path, arcname.as_posix())


def main(argv: List[str]) -> int:
    skills_root = SKILLS_ROOT
    out_dir = Path(argv[0]).resolve() if argv else DEFAULT_OUT

    # Lint first so we never package bad metadata.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from validate_skills import main as validate_main  # noqa: WPS433

    rc = validate_main([])
    if rc != 0:
        return rc

    skills = _iter_skill_dirs(skills_root)
    if not skills:
        print("no skills found under", skills_root, file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)

    print()
    for d in skills:
        out_zip = out_dir / f"{d.name}.zip"
        _zip_skill(d, out_zip)
        size_kb = out_zip.stat().st_size / 1024
        print(f"  packaged  {d.name:<22s} -> {out_zip}  ({size_kb:.1f} KB)")

    print(f"\n[skills-package] {len(skills)} skill(s) packaged into {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
