# -*- coding: utf-8 -*-
"""Package each ``ai_cli/skills/<name>/`` into a standalone ``.zip``.

The output zips can be:

- Uploaded to claude.ai as Skills (drag-and-drop in the web UI)
- Passed to the Anthropic Agent SDK as a skill directory (after extracting)
- Distributed as a single artifact alongside the project source

**IMPORTANT**: a skill zip is a *contract*, not a self-contained program.
``SKILL.md`` tells the agent to call ``python -m ai_cli stock-data ...``,
which still needs the ``daily_stock_analysis`` project on ``PYTHONPATH``
(or installed). See ``ai_cli/skills/README.md`` for runtime prereqs.

Usage::

    python ai_cli/skills/_package.py            # → ai_cli/skills/_dist/
    python ai_cli/skills/_package.py /tmp/out   # → /tmp/out/

Validates frontmatter first via ``_validate.py``; aborts on any schema error.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path
from typing import List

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
        for path in skill_dir.rglob("*"):
            if path.is_dir():
                continue
            # Skip caches & compiled bytecode
            if "__pycache__" in path.parts:
                continue
            if path.suffix in EXCLUDE_FILE_SUFFIXES:
                continue
            arcname = path.relative_to(skill_dir.parent)
            zf.write(path, arcname.as_posix())


def main(argv: List[str]) -> int:
    skills_root = Path(__file__).resolve().parent
    out_dir = Path(argv[0]).resolve() if argv else (skills_root / "_dist")

    # Lint first so we never package bad metadata.
    from ai_cli.skills._validate import main as _validate_main
    rc = _validate_main([])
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
