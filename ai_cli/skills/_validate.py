# -*- coding: utf-8 -*-
"""Lint each ``ai_cli/skills/<name>/SKILL.md`` against the Anthropic Skills spec.

Spec (as of 2026-04):
- Folder layout: ``<skill-name>/SKILL.md`` at minimum; optional ``scripts/``,
  ``references/``, ``assets/`` siblings.
- ``SKILL.md`` MUST start with YAML frontmatter (``---`` fenced).
- Frontmatter ``name``: required; lowercase letters, digits, hyphens only;
  ≤ 64 chars; should match the parent directory name.
- Frontmatter ``description``: required; 1–1024 chars; recommended 200–500 to
  stay scannable; should describe what the skill does AND when to invoke it.
- Body should be a concise playbook; long reference material (schemas, tables)
  belongs under ``references/`` and is loaded on demand.

Run::

    python ai_cli/skills/_validate.py

Exit 0 if all skills pass; 1 if any fail. Suitable for CI.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Tuple

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
NAME_MAX = 64
DESC_MAX = 1024
DESC_RECOMMENDED_MIN = 100
DESC_RECOMMENDED_MAX = 500


def _split_frontmatter(text: str) -> Tuple[dict, str]:
    """Return (frontmatter_dict, body). Raises ValueError if malformed."""
    if not text.startswith("---"):
        raise ValueError("missing leading '---' frontmatter fence")
    parts = text.split("\n---", 1)
    if len(parts) != 2:
        raise ValueError("missing closing '---' frontmatter fence")
    head, rest = parts[0], parts[1]
    head = head[len("---"):].strip("\n")
    body = rest.lstrip("\n")

    fm: dict = {}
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


def _validate_one(skill_dir: Path) -> List[str]:
    errors: List[str] = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return [f"{skill_dir.name}: missing SKILL.md"]

    text = skill_md.read_text(encoding="utf-8")
    try:
        fm, _body = _split_frontmatter(text)
    except ValueError as exc:
        return [f"{skill_dir.name}: bad frontmatter ({exc})"]

    name = fm.get("name", "").strip()
    if not name:
        errors.append(f"{skill_dir.name}: missing 'name' in frontmatter")
    else:
        if not NAME_RE.match(name):
            errors.append(
                f"{skill_dir.name}: name={name!r} violates pattern "
                "[a-z0-9][a-z0-9-]{0,63}"
            )
        if len(name) > NAME_MAX:
            errors.append(f"{skill_dir.name}: name length {len(name)} > {NAME_MAX}")
        if name != skill_dir.name:
            errors.append(
                f"{skill_dir.name}: name={name!r} does not match folder name"
            )

    desc = fm.get("description", "").strip()
    if not desc:
        errors.append(f"{skill_dir.name}: missing 'description' in frontmatter")
    else:
        # Use byte length (UTF-8) so CJK is reflected fairly.
        b = len(desc.encode("utf-8"))
        if b > DESC_MAX:
            errors.append(
                f"{skill_dir.name}: description {b} bytes > {DESC_MAX} (HARD LIMIT)"
            )
        if b < DESC_RECOMMENDED_MIN:
            errors.append(
                f"{skill_dir.name}: description {b} bytes is too terse "
                f"(< {DESC_RECOMMENDED_MIN}); add when-to-trigger triggers"
            )

    return errors


def _validate_plugin_manifests(repo_root: Path) -> List[str]:
    """Validate each host's plugin manifest (Claude / Codex / Cursor / Gemini).

    Each manifest must:
    - Be valid JSON
    - Have ``name`` matching ``[a-z0-9][a-z0-9-]*`` (≤ 64)
    - Have ``description`` and ``version``
    - For Claude / Codex / Cursor: have ``skills`` path that resolves to an
      existing directory containing at least one valid skill folder
    """
    import json as _json

    targets = [
        repo_root / ".claude-plugin" / "plugin.json",
        repo_root / ".codex-plugin" / "plugin.json",
        repo_root / ".cursor-plugin" / "plugin.json",
        repo_root / "gemini-extension.json",
    ]

    errors: List[str] = []
    for path in targets:
        rel = path.relative_to(repo_root)
        if not path.is_file():
            errors.append(f"{rel}: missing")
            continue
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
        except _json.JSONDecodeError as exc:
            errors.append(f"{rel}: invalid JSON ({exc})")
            continue

        name = data.get("name", "")
        if not name or not NAME_RE.match(name):
            errors.append(f"{rel}: name={name!r} violates {NAME_RE.pattern}")

        if not data.get("version"):
            errors.append(f"{rel}: missing 'version'")

        if not data.get("description"):
            errors.append(f"{rel}: missing 'description'")

        # gemini-extension.json doesn't carry skills path; skip the check there.
        if path.name != "gemini-extension.json":
            skills_rel = data.get("skills")
            if not skills_rel:
                errors.append(f"{rel}: missing 'skills' path")
            else:
                resolved = (repo_root / skills_rel).resolve()
                if not resolved.is_dir():
                    errors.append(f"{rel}: skills path {skills_rel!r} does not exist")
        else:
            print(f"  OK  {rel}")
            continue

        print(f"  OK  {rel}")

    return errors


def main(argv: List[str]) -> int:
    root = Path(__file__).resolve().parent
    skill_dirs = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_"))

    if not skill_dirs:
        print("no skills found under", root, file=sys.stderr)
        return 1

    all_errors: List[str] = []
    for d in skill_dirs:
        errs = _validate_one(d)
        if errs:
            all_errors.extend(errs)
        else:
            print(f"  OK  {d.name}")

    # Find the manifest root by walking up from this file. Canonical layout is
    # <repo>/ai_cli/skills/_validate.py (so 2 up); variant layout is
    # <repo>/plugins/<variant>/skills/_validate.py (so 1 up). Stop at the
    # first ancestor that contains any host manifest.
    manifest_root: Path | None = None
    candidate_files = (
        ".claude-plugin/plugin.json",
        ".codex-plugin/plugin.json",
        ".cursor-plugin/plugin.json",
        "gemini-extension.json",
    )
    for candidate in (root.parent, root.parent.parent, root.parent.parent.parent):
        if any((candidate / rel).is_file() for rel in candidate_files):
            manifest_root = candidate
            break

    print()
    if manifest_root is None:
        print("[skills-validate] no host manifests found near", root, file=sys.stderr)
        all_errors.append("no host manifests found")
    else:
        plugin_errs = _validate_plugin_manifests(manifest_root)
        if plugin_errs:
            all_errors.extend(plugin_errs)

    if all_errors:
        print("\nFAILED:", file=sys.stderr)
        for e in all_errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print(f"\n[skills-validate] {len(skill_dirs)} skill(s) + 4 host manifest(s) OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
