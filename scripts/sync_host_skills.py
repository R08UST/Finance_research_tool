# -*- coding: utf-8 -*-
"""Mirror top-level ``skills/fin-*`` into a host's project skill directory.

Host directories are *not committed*; this script syncs the canonical
``skills/fin-*`` tree into either:

- ``.claude/skills/``  (Claude Code project skills)  -- ``--host claude``
- ``.agents/skills/``  (Codex / generic agents dir)   -- ``--host agents``

Safety rules:

- Only directories starting with ``fin-`` are ever created, updated or removed
  in the target. Non ``fin-*`` entries are never touched.
- Every synced Markdown file starts with the header
  ``<!-- DO NOT EDIT: synced from skills/ -->``.
- If an existing target file has a newer mtime than its source (i.e. someone
  edited the synced copy), the script refuses to overwrite it unless
  ``--force`` is given. Refusals cause exit code 1.
- ``--check`` performs a read-only drift check (exit 1 on any drift).

Usage::

    python scripts/sync_host_skills.py                 # -> .claude/skills/
    python scripts/sync_host_skills.py --host agents   # -> .agents/skills/
    python scripts/sync_host_skills.py --check --host claude
    python scripts/sync_host_skills.py --force
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "skills"
HEADER_LINE = "<!-- DO NOT EDIT: synced from skills/ -->"
HEADER = HEADER_LINE + "\n"
TEXT_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".py", ".sh", ".cmd"}

HOST_DIRS = {
    "claude": REPO_ROOT / ".claude" / "skills",
    "agents": REPO_ROOT / ".agents" / "skills",
}


def _iter_source_skills() -> List[Path]:
    if not SKILLS_ROOT.is_dir():
        return []
    out: List[Path] = []
    for p in sorted(SKILLS_ROOT.iterdir()):
        if p.is_dir() and p.name.startswith("fin-") and (p / "SKILL.md").is_file():
            out.append(p)
    return out


def _file_bytes(src: Path) -> bytes:
    data = src.read_bytes()
    if src.suffix.lower() in TEXT_SUFFIXES:
        # Normalize CRLF -> LF for synced markdown/text.
        data = data.replace(b"\r\n", b"\n")
        if not data.startswith(HEADER_LINE.encode("utf-8")):
            data = HEADER.encode("utf-8") + data
    return data


def _sync_plan(target_root: Path) -> Tuple[Dict[Path, Path], List[Path]]:
    """Return (desired_files {rel_to_target: source}, stale_paths)."""
    desired: Dict[Path, Path] = {}
    for skill_dir in _iter_source_skills():
        for src in sorted(skill_dir.rglob("*")):
            if src.is_dir():
                continue
            if "__pycache__" in src.parts or src.suffix == ".pyc":
                continue
            rel = src.relative_to(SKILLS_ROOT)
            desired[rel] = src

    stale: List[Path] = []
    if target_root.is_dir():
        for entry in sorted(target_root.iterdir()):
            if not entry.name.startswith("fin-"):
                continue
            if entry.is_file():
                stale.append(entry)
                continue
            for path in sorted(entry.rglob("*")):
                if path.is_dir():
                    continue
                rel = path.relative_to(target_root)
                if rel not in desired:
                    stale.append(path)
    return desired, stale


def _needs_update(target: Path, src: Path) -> bool:
    if not target.is_file():
        return True
    try:
        return target.read_bytes() != _file_bytes(src)
    except OSError:
        return True


def _is_target_newer(target: Path, src: Path) -> bool:
    if not target.is_file():
        return False
    try:
        return target.stat().st_mtime > src.stat().st_mtime + 1e-6
    except OSError:
        return False


def _prune_empty_dirs(root: Path) -> None:
    if not root.is_dir():
        return
    for entry in sorted(root.iterdir()):
        if not entry.name.startswith("fin-") or not entry.is_dir():
            continue
        for sub in sorted((p for p in entry.rglob("*") if p.is_dir()), reverse=True):
            try:
                sub.rmdir()
            except OSError:
                pass
        try:
            entry.rmdir()
        except OSError:
            pass


def run_sync(target_root: Path, check_only: bool = False, force: bool = False) -> int:
    sources = _iter_source_skills()
    if not sources:
        print(f"no fin-* skills found under {SKILLS_ROOT}", file=sys.stderr)
        return 1

    desired, stale = _sync_plan(target_root)
    drift: List[str] = []
    refused: List[str] = []
    updated: List[str] = []
    removed: List[str] = []

    for rel, src in desired.items():
        target = target_root / rel
        if not _needs_update(target, src):
            continue
        drift.append(str(rel))
        if check_only:
            continue
        if _is_target_newer(target, src) and not force:
            refused.append(
                f"{rel} (target is newer than source; use --force to overwrite)"
            )
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_file_bytes(src))
        updated.append(str(rel))

    for path in stale:
        rel = path.relative_to(target_root)
        drift.append(f"stale:{rel}")
        if check_only:
            continue
        try:
            path.unlink()
            removed.append(str(rel))
        except OSError as exc:
            refused.append(f"{rel} (delete failed: {exc})")

    if check_only:
        if drift:
            print(f"[sync-host-skills] DRIFT detected in {target_root}:", file=sys.stderr)
            for item in drift:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print(f"[sync-host-skills] OK — {target_root} matches skills/")
        return 0

    if not check_only:
        _prune_empty_dirs(target_root)

    for item in refused:
        print(f"  REFUSED  {item}", file=sys.stderr)
    for item in updated:
        print(f"  synced   {item}")
    for item in removed:
        print(f"  removed  {item}")

    if refused:
        print(
            f"\n[sync-host-skills] {len(updated)} updated, {len(removed)} removed, "
            f"{len(refused)} refused ({target_root})",
            file=sys.stderr,
        )
        return 1

    print(
        f"\n[sync-host-skills] {len(updated)} updated, {len(removed)} removed -> {target_root}"
    )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Mirror skills/fin-* into .claude/skills or .agents/skills",
    )
    parser.add_argument(
        "--host",
        choices=sorted(HOST_DIRS.keys()),
        default="claude",
        help="Target host directory (default: claude -> .claude/skills/)",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Explicit target directory (overrides --host)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Read-only drift check; exit 1 if target differs from skills/",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite target files even if newer than their source",
    )
    args = parser.parse_args(argv)

    target = Path(args.target).resolve() if args.target else HOST_DIRS[args.host]
    try:
        target.relative_to(REPO_ROOT)
    except ValueError:
        pass  # explicit external target is allowed

    return run_sync(target, check_only=args.check, force=args.force)


if __name__ == "__main__":
    sys.exit(main())
