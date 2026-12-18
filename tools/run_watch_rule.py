#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run a YAML watch rule against a watch-profile bundle.

Usage::

    .venv/bin/python tools/run_watch_rule.py --rule watchlist/rules/601689_拓普集团.yaml
    .venv/bin/python tools/run_watch_rule.py --rule <yaml> --json
    .venv/bin/python tools/run_watch_rule.py --rule <yaml> --bundle saved_bundle.json

Without ``--bundle`` the script fetches ``ai_cli bundle --profile watch
--detail full`` exactly once for the rule's code.  With ``--bundle`` it is
100% offline.

Output: deterministic Markdown brief by default, or single-line JSON with
``--json`` (contains ``needs_agent_review`` and ``review_reasons``).

Exit-code contract
------------------
- ``0``  evaluation ok and ``needs_agent_review == false`` (quiet — skip LLM)
- ``10`` evaluation ok and ``needs_agent_review == true`` (agent review needed)
- ``2``  bad arguments / invalid rule YAML / unreadable bundle file
- ``1``  unexpected runtime / fetch failure
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.watch_rules import (  # noqa: E402
    evaluate_watch_rules,
    load_rule,
)

STATE_DISPLAY = {
    "TRIGGERED": "🔴 TRIGGERED",
    "NOT_TRIGGERED": "🟢 NOT_TRIGGERED",
    "PENDING": "⬜ PENDING",
    "PENDING_VERIFY": "⚠ PENDING_VERIFY",
    "UNKNOWN": "❓ UNKNOWN",
}


def _fmt_num(v: Any, nd: int = 2) -> str:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{float(v):.{nd}f}"
    return "—"


def _md_cell(s: Any) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def render_brief(ev: Dict[str, Any]) -> str:
    """Deterministic Markdown brief — no LLM, same input → same output."""
    lines: List[str] = []
    code = ev.get("code") or "?"
    name = ev.get("name") or code
    as_of = ev.get("as_of_date") or "?"
    review = bool(ev.get("needs_agent_review"))
    lines.append(f"# 规则盯盘简报 · {name}({code}) · {as_of}")
    lines.append("")
    lines.append(
        f"- 规则版本：v{ev.get('rule_version')} | "
        f"是否需要 agent 复核：**{'YES' if review else 'NO'}** | "
        f"数据降级：{'YES' if ev.get('degraded') else 'NO'}"
    )
    levels = ev.get("levels") or {}
    chip = ev.get("chip") or {}
    lines.append(
        f"- 现价：{_fmt_num(levels.get('price'))} | 筹码底：{_fmt_num(levels.get('floor'))}"
        f"（source={chip.get('source')}{', stale=' + str(chip.get('stale_date')) if chip.get('stale_date') else ''}）"
        f" | MA5：{_fmt_num(levels.get('ma5'))} | MA20：{_fmt_num(levels.get('ma20'))}"
        f" | MA60：{_fmt_num(levels.get('ma60'))} | 成本线：{_fmt_num(levels.get('avg_cost'))}"
    )
    lines.append(f"- 今日动作：{ev.get('action') or '—'}")
    lines.append("")

    lines.append("## 价格 / 技术触发器")
    lines.append("")
    lines.append("| ID | 触发器 | 状态 | 当前 | 阈值 | 说明 |")
    lines.append("|---|---|---|---|---|---|")
    rows = list(ev.get("price_triggers") or [])
    inv = ev.get("invalidation")
    if isinstance(inv, dict):
        rows.append(inv)
    for row in rows:
        lines.append(
            f"| {_md_cell(row.get('id'))} | {_md_cell(row.get('label'))} | "
            f"{_md_cell(STATE_DISPLAY.get(row.get('state'), row.get('state')))} | "
            f"{_md_cell(row.get('current'))} | {_md_cell(row.get('threshold'))} | "
            f"{_md_cell(row.get('reason') or '')} |"
        )
    lines.append("")

    fund = ev.get("fundamental_triggers") or {}
    lines.append("## 公告 / 基本面触发器")
    lines.append("")
    lines.append(
        f"- 状态：**{STATE_DISPLAY.get(fund.get('state'), fund.get('state'))}**"
        f"（窗口 {fund.get('window_days', '?')} 天；自动确认基本面：否）"
    )
    if fund.get("reason"):
        lines.append(f"- 说明：{fund.get('reason')}")
    for hit in (fund.get("hits") or [])[:10]:
        tag = "澄清/否认" if hit.get("negated") else "命中"
        lines.append(
            f"- [{tag}] {hit.get('date') or '—'} {hit.get('title')}"
            f"（关键词：{', '.join(hit.get('matched_keywords') or [])}）"
        )
    lines.append("")

    lines.append("## 假设复核")
    lines.append("")
    lines.append("| ID | 状态 | 复核日 | 逾期 | 假设 | 理由 |")
    lines.append("|---|---|---|---|---|---|")
    for h in ev.get("hypotheses") or []:
        lines.append(
            f"| {_md_cell(h.get('id'))} | {_md_cell(h.get('state'))} | "
            f"{_md_cell(h.get('next_review_date'))} | "
            f"{'是 (' + str(h.get('days_overdue')) + '天)' if h.get('overdue') else '否'} | "
            f"{_md_cell(h.get('statement'))} | {_md_cell(h.get('reason') or '')} |"
        )
    lines.append("")

    quality = ev.get("quality_checks") or {}
    lines.append("## 数据质量检查")
    lines.append("")
    lines.append(f"- 总体：{quality.get('status')}")
    for slot in quality.get("critical_slots") or []:
        entry = (quality.get("slots") or {}).get(slot) or {}
        lines.append(
            f"- {slot}: {entry.get('status')}"
            + (f" — {entry.get('reason')}" if entry.get("reason") else "")
        )
    lines.append("")

    lines.append("## Agent 复核")
    lines.append("")
    if review:
        for reason in ev.get("review_reasons") or []:
            lines.append(f"- {reason}")
    else:
        lines.append("- 无触发、无待核查公告、无逾期假设、无关键数据 UNKNOWN → 静默，无需调用 LLM。")
    lines.append("")
    lines.append("_本简报由本地规则引擎确定性生成，未调用 LLM；技术参考，非投资建议。_")
    lines.append("")
    return "\n".join(lines)


def _load_bundle_file(path: str) -> Any:
    if path == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(path).read_text(encoding="utf-8")
    return json.loads(raw)


def _fetch_bundle(code: str) -> Any:
    proc = subprocess.run(
        [
            sys.executable, "-m", "ai_cli", "bundle",
            "--profile", "watch", "--codes", code, "--detail", "full",
        ],
        cwd=str(ROOT), capture_output=True, text=True, timeout=240,
    )
    out = (proc.stdout or "").strip()
    if not out:
        raise RuntimeError(
            f"bundle fetch produced no stdout (rc={proc.returncode}): "
            f"{(proc.stderr or '')[-300:]}"
        )
    return json.loads(out)


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Evaluate a YAML watch rule against a watch-profile bundle.",
    )
    ap.add_argument("--rule", required=True, help="watchlist/rules/<code>_<name>.yaml")
    ap.add_argument("--json", action="store_true", help="输出单行 JSON（含 needs_agent_review）")
    ap.add_argument("--bundle", default=None,
                    help="离线模式：读取已保存的 bundle JSON（' - ' 表示 stdin）")
    ap.add_argument("--as-of", dest="as_of", default=None,
                    help="覆盖评估日期 YYYY-MM-DD（默认用 bundle as_of / 今天）")
    ap.add_argument("--chip-cache", dest="chip_cache", default=None,
                    help="可选筹码缓存 JSON（仅在实时 chip 缺失时作为明确标注的 fallback）")
    args = ap.parse_args(argv)

    try:
        rule = load_rule(args.rule)
    except (ValueError, OSError, RuntimeError) as exc:
        sys.stderr.write(f"error: invalid rule: {exc}\n")
        return 2

    if args.bundle is not None:
        try:
            bundle_result = _load_bundle_file(args.bundle)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"error: failed to read --bundle {args.bundle}: {exc}\n")
            return 2
    else:
        try:
            bundle_result = _fetch_bundle(str(rule.get("code") or ""))
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"error: bundle fetch failed: {exc}\n")
            return 1

    chip_cache = None
    if args.chip_cache:
        try:
            chip_cache = json.loads(Path(args.chip_cache).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"warning: ignored unreadable --chip-cache: {exc}\n")
            chip_cache = None

    try:
        ev = evaluate_watch_rules(
            rule, bundle_result, as_of_date=args.as_of, chip_cache=chip_cache,
        )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"error: evaluation failed: {type(exc).__name__}: {exc}\n")
        return 1

    if args.json:
        print(json.dumps(ev, ensure_ascii=False, default=str))
    else:
        print(render_brief(ev))
    return 10 if ev.get("needs_agent_review") else 0


if __name__ == "__main__":
    raise SystemExit(main())
