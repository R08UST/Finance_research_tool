# -*- coding: utf-8 -*-
"""Build "split" plugin variants alongside the canonical full pack.

Instead of a single 7-skill install, this materializes scoped subsets that
hosts can install on their own:

- ``finance-data``      — analyze-stock, market-review, analyze-disclosure,
                          analyze-sentiment, strategy-analysis
- ``finance-portfolio`` — analyze-portfolio, backtest

Each variant tree contains:

- ``.claude-plugin/plugin.json``
- ``.codex-plugin/plugin.json``
- ``.cursor-plugin/plugin.json``
- ``gemini-extension.json``
- ``skills/<skill-name>/`` (copied verbatim from ``ai_cli/skills/``)

The canonical ``.claude-plugin/`` etc. at the repo root continue to point at
``./ai_cli/skills/`` and remain the recommended "install everything" path.

Default output: ``plugins/`` (local generated artifact, git-ignored).
Release builds pass ``--out dist/plugin-variants`` and upload zipped variants.

Usage::

    python tools/build_plugin_variants.py
    python tools/build_plugin_variants.py --out dist/plugin-variants
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "ai_cli" / "skills"

VARIANTS: Dict[str, Dict] = {
    "finance-data": {
        "skills": [
            "analyze-stock",
            "market-review",
            "analyze-disclosure",
            "analyze-sentiment",
            "strategy-analysis",
            "notebook-research",
        ],
        "description": (
            "A-share / HK / US individual stock, ETF, fund, market recap, "
            "disclosure, sentiment and NotebookLM deep-research skills. CLI "
            "returns raw data; the agent writes the analysis. No portfolio / "
            "backtest dependency."
        ),
        "short": "Stock / ETF / fund / market data skills (read-only).",
        "default_prompt": [
            "帮我分析下 600519",
            "今天大盘怎么样",
            "用 chan_theory 看 600519",
            "600519 最近有什么公告",
            "茅台散户情绪怎么样",
            "深度研究 600519",
        ],
    },
    "finance-portfolio": {
        "skills": [
            "analyze-portfolio",
            "backtest",
        ],
        "description": (
            "Portfolio + backtest skills built on the project's local SQLite "
            "PortfolioService and BacktestService. Requires the host project "
            "checkout (.env with STOCK_LIST + a populated portfolio DB)."
        ),
        "short": "Portfolio snapshot + backtest summary skills.",
        "default_prompt": [
            "我现在持仓怎么样",
            "bull_trend 策略最近表现",
            "我之前对 600519 的分析准不准",
        ],
    },
}

VERSION = "0.2.0"
LICENSE = "MIT"
AUTHOR = {"name": "Finance_research_tool contributors"}
KEYWORDS = [
    "stocks",
    "a-share",
    "hk-stocks",
    "us-stocks",
    "etf",
    "mutual-funds",
    "agent-skills",
]


def _write_json(path: Path, data: Dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _copy_skill(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _build_one(variant: str, spec: Dict, out_root: Path) -> Path:
    target = out_root / variant
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    # Copy SKILL trees
    skills_dir = target / "skills"
    skills_dir.mkdir()
    missing: List[str] = []
    for skill in spec["skills"]:
        src = SKILLS_ROOT / skill
        if not (src / "SKILL.md").is_file():
            missing.append(skill)
            continue
        _copy_skill(src, skills_dir / skill)

    if missing:
        raise SystemExit(
            f"variant {variant!r}: missing source skill(s): {missing} "
            f"(checked under {SKILLS_ROOT})"
        )

    # Copy validators / packagers so the variant is self-lintable
    for fname in ("_validate.py", "_package.py"):
        src = SKILLS_ROOT / fname
        if src.is_file():
            shutil.copy2(src, skills_dir / fname)

    # Manifests
    desc = spec["description"]
    short = spec["short"]
    prompts = spec["default_prompt"]

    _write_json(target / ".claude-plugin" / "plugin.json", {
        "name": variant,
        "description": desc,
        "version": VERSION,
        "author": AUTHOR,
        "license": LICENSE,
        "keywords": KEYWORDS + [variant.replace("finance-", "")],
        "skills": "./skills/",
    })

    _write_json(target / ".codex-plugin" / "plugin.json", {
        "name": variant,
        "version": VERSION,
        "description": short,
        "author": AUTHOR,
        "license": LICENSE,
        "keywords": KEYWORDS + [variant.replace("finance-", "")],
        "skills": "./skills/",
        "interface": {
            "displayName": variant.replace("-", " ").title(),
            "shortDescription": short,
            "longDescription": desc,
            "developerName": AUTHOR["name"],
            "category": "Finance",
            "capabilities": ["Read", "Interactive"],
            "defaultPrompt": prompts,
        },
    })

    _write_json(target / ".cursor-plugin" / "plugin.json", {
        "name": variant,
        "displayName": variant.replace("-", " ").title(),
        "description": short,
        "version": VERSION,
        "author": AUTHOR,
        "license": LICENSE,
        "keywords": KEYWORDS + [variant.replace("finance-", "")],
        "skills": "./skills/",
    })

    _write_json(target / "gemini-extension.json", {
        "name": variant,
        "description": short,
        "version": VERSION,
        "contextFileName": "README.md",
    })

    # Pointer README so the variant directory is self-documenting
    readme = (
        f"# {variant}\n\n"
        f"{desc}\n\n"
        "This is a generated variant of the canonical "
        "[`Finance_research_tool`](https://github.com/) plugin. "
        "Re-build with::\n\n"
        "    python tools/build_plugin_variants.py\n\n"
        "## Skills bundled in this variant\n\n"
        + "\n".join(f"- `{s}`" for s in spec["skills"])
        + "\n"
    )
    (target / "README.md").write_text(readme, encoding="utf-8")

    return target


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(REPO_ROOT / "plugins"),
        help="output root for variant trees (default: ./plugins)",
    )
    parser.add_argument(
        "--variants",
        nargs="*",
        default=list(VARIANTS),
        help="subset of variants to build (default: all)",
    )
    args = parser.parse_args(argv)

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    print(f"[build-variants] source skills: {SKILLS_ROOT}")
    print(f"[build-variants] output:        {out_root}\n")

    for variant in args.variants:
        if variant not in VARIANTS:
            print(f"  SKIP  unknown variant {variant!r}", file=sys.stderr)
            continue
        target = _build_one(variant, VARIANTS[variant], out_root)
        skill_count = len(VARIANTS[variant]["skills"])
        print(f"  built {variant:<22s} -> {target}  ({skill_count} skills)")

    print(f"\n[build-variants] {len(args.variants)} variant(s) ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
