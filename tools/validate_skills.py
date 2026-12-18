# -*- coding: utf-8 -*-
"""Validate the top-level ``skills/fin-*/SKILL.md`` tree and host manifests.

Rules (v0.4, two-layer ``fin-*`` skill contract):

- Every top-level ``skills/<dir>/`` contains ``SKILL.md`` with YAML frontmatter.
- Frontmatter ``name`` must equal the directory name and start with ``fin-``
  (pattern ``[a-z0-9][a-z0-9-]{0,63}``).
- Frontmatter ``description`` is 1–1024 UTF-8 bytes.
- Body of each SKILL.md is strictly <= 8192 UTF-8 bytes (references hold the
  long schemas).
- No ``$PY -m ai_cli`` / bare ``python -m ai_cli`` invocations: commands must
  go through the ``scripts/fin`` / ``scripts/fin.cmd`` executors.
- Every relative ``references/...`` link inside a skill resolves to a file that
  lives inside that same skill's own directory.
- Host plugin manifests exist, are valid JSON, and their ``skills`` path points
  to ``./skills/``.

Run::

    python tools/validate_skills.py

Exit 0 if all checks pass; 1 otherwise.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "skills"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
NAME_MAX = 64
DESC_MAX = 1024
BODY_MAX = 8192
EXPECTED_SKILLS_PATH = "./skills/"

_REF_LINK_RE = re.compile(r"\]\(([^)]+)\)")
_REF_WORD_RE = re.compile(r"references/[A-Za-z0-9._/-]+")
_BANNED_CMD_PATTERNS = (
    re.compile(r"\$PY\s+-m\s+ai_cli\b"),
    re.compile(r"(?<![\w.-])python3?\s+-m\s+ai_cli\b"),
)

HOST_MANIFESTS = (
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
    ".cursor-plugin/plugin.json",
    "gemini-extension.json",
)


def _split_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Return (frontmatter_dict, body). Raises ValueError if malformed."""
    if not text.startswith("---"):
        raise ValueError("missing leading '---' frontmatter fence")
    parts = text.split("\n---", 1)
    if len(parts) != 2:
        raise ValueError("missing closing '---' frontmatter fence")
    head = parts[0][len("---"):].strip("\n")
    body = parts[1].lstrip("\n")

    fm: Dict[str, str] = {}
    current_key = None
    for raw_line in head.splitlines():
        if raw_line.startswith("  ") and current_key:
            fm[current_key] = (fm[current_key] + " " + raw_line.strip()).strip()
            continue
        if ":" not in raw_line:
            continue
        key, value = raw_line.split(":", 1)
        current_key = key.strip()
        fm[current_key] = value.strip()
    return fm, body


def _validate_references(skill_dir: Path, name: str, text: str) -> List[str]:
    errors: List[str] = []
    refs_dir = skill_dir / "references"
    found: List[str] = []

    for match in _REF_LINK_RE.finditer(text):
        target = match.group(1).strip().split()[0]
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        if target.startswith("references/"):
            found.append(target)
    for match in _REF_WORD_RE.finditer(text):
        token = match.group(0).rstrip(".,;:)`'\"")
        if token not in found:
            found.append(token)

    for rel in sorted(set(found)):
        resolved = (skill_dir / rel).resolve()
        try:
            resolved.relative_to(skill_dir.resolve())
        except ValueError:
            errors.append(f"{name}: reference {rel!r} escapes the skill directory")
            continue
        if not resolved.is_file():
            errors.append(f"{name}: referenced file {rel!r} does not exist")
        if rel.startswith("references/") and not rels_in_dir(skill_dir, resolved):
            errors.append(f"{name}: reference {rel!r} is not inside its own references/")

    # Warn-free check: references dir should not be empty if present.
    if refs_dir.is_dir() and not any(p.is_file() for p in refs_dir.rglob("*")):
        errors.append(f"{name}: references/ directory is empty")
    return errors


def rels_in_dir(skill_dir: Path, resolved: Path) -> bool:
    try:
        resolved.relative_to(skill_dir.resolve())
        return True
    except ValueError:
        return False


def validate_skill_dir(skill_dir: Path) -> List[str]:
    errors: List[str] = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return [f"{skill_dir.name}: missing SKILL.md"]

    text = skill_md.read_text(encoding="utf-8")
    try:
        fm, body = _split_frontmatter(text)
    except ValueError as exc:
        return [f"{skill_dir.name}: bad frontmatter ({exc})"]

    name = fm.get("name", "").strip()
    if not name:
        errors.append(f"{skill_dir.name}: missing 'name' in frontmatter")
    else:
        if not NAME_RE.match(name):
            errors.append(
                f"{skill_dir.name}: name={name!r} violates pattern [a-z0-9][a-z0-9-]{{0,63}}"
            )
        if len(name) > NAME_MAX:
            errors.append(f"{skill_dir.name}: name length {len(name)} > {NAME_MAX}")
        if not name.startswith("fin-"):
            errors.append(f"{skill_dir.name}: name={name!r} must start with 'fin-'")
        if name != skill_dir.name:
            errors.append(f"{skill_dir.name}: name={name!r} does not match folder name")

    desc = fm.get("description", "").strip()
    if not desc:
        errors.append(f"{skill_dir.name}: missing 'description' in frontmatter")
    else:
        desc_bytes = len(desc.encode("utf-8"))
        if desc_bytes > DESC_MAX:
            errors.append(
                f"{skill_dir.name}: description {desc_bytes} bytes > {DESC_MAX} (HARD LIMIT)"
            )

    body_bytes = len(body.encode("utf-8"))
    if body_bytes > BODY_MAX:
        errors.append(
            f"{skill_dir.name}: body {body_bytes} bytes > {BODY_MAX} "
            f"(move details to references/)"
        )

    for pat in _BANNED_CMD_PATTERNS:
        m = pat.search(text)
        if m:
            errors.append(
                f"{skill_dir.name}: banned command {m.group(0)!r}; use scripts/fin or scripts/fin.cmd"
            )

    errors.extend(_validate_references(skill_dir, skill_dir.name, text))
    return errors


def validate_manifests(repo_root: Path = REPO_ROOT) -> List[str]:
    errors: List[str] = []
    for rel in HOST_MANIFESTS:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"{rel}: missing")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{rel}: invalid JSON ({exc})")
            continue
        name = data.get("name", "")
        if not name or not NAME_RE.match(name):
            errors.append(f"{rel}: name={name!r} violates {NAME_RE.pattern}")
        if not data.get("version"):
            errors.append(f"{rel}: missing 'version'")
        if not data.get("description"):
            errors.append(f"{rel}: missing 'description'")
        if "skills" not in data:
            errors.append(f"{rel}: missing 'skills' path")
            continue
        skills_rel = data.get("skills")
        if skills_rel != EXPECTED_SKILLS_PATH:
            errors.append(
                f"{rel}: skills path {skills_rel!r} must be {EXPECTED_SKILLS_PATH!r}"
            )
        resolved = (repo_root / str(skills_rel)).resolve()
        if not resolved.is_dir():
            errors.append(f"{rel}: skills path {skills_rel!r} does not exist")
    return errors


def main(argv: List[str] | None = None) -> int:
    skills_root = SKILLS_ROOT
    if not skills_root.is_dir():
        print(f"no skills directory found at {skills_root}", file=sys.stderr)
        return 1

    skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir())
    if not skill_dirs:
        print(f"no skill folders found under {skills_root}", file=sys.stderr)
        return 1

    all_errors: List[str] = []
    for d in skill_dirs:
        errs = validate_skill_dir(d)
        if errs:
            all_errors.extend(errs)
        else:
            print(f"  OK  {d.name}")

    print()
    plugin_errs = validate_manifests(REPO_ROOT)
    if plugin_errs:
        all_errors.extend(plugin_errs)
    else:
        for rel in HOST_MANIFESTS:
            print(f"  OK  {rel}")

    if all_errors:
        print("\nFAILED:", file=sys.stderr)
        for e in all_errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print(
        f"\n[skills-validate] {len(skill_dirs)} skill(s) + "
        f"{len(HOST_MANIFESTS)} host manifest(s) OK"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
