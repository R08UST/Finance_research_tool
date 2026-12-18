#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Research index — machine-readable overview of theses, hypotheses, reports.

Scans:

- ``watchlist/rules/*.yaml`` (thesis baseline + hypothesis IDs + rule version)
- ``watchlist/reports/*.md`` (latest report date per code)
- ``research_reports/**/*.md`` (if the directory exists)
- optional SQLite DB (``--db path``) for latest ``analysis_history`` date

Default output is single-line JSON; ``--brief`` prints a human-readable table.

Usage::

    .venv/bin/python tools/research_index.py
    .venv/bin/python tools/research_index.py --brief
    .venv/bin/python tools/research_index.py --db data/stock_analysis.db
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.watch_rules import (  # noqa: E402
    find_rule_files,
    find_theme_files,
    load_rule,
    load_theme,
    summarize_themes,
    validate_rule_doc,
)

_REPORT_STEM_RE = re.compile(r"^(?P<code>.+?)_(?P<date>\d{4}-\d{2}-\d{2})$")


def _parse_date(s: Any) -> Optional[date]:
    if isinstance(s, datetime):
        return s.date()
    if isinstance(s, date):
        return s
    txt = str(s or "").strip()[:10]
    try:
        return datetime.strptime(txt, "%Y-%m-%d").date()
    except ValueError:
        return None


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def _scan_reports(dirs: List[Path], root: Path) -> Dict[str, Dict[str, Any]]:
    found: Dict[str, Dict[str, Any]] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for md in sorted(d.rglob("*.md")):
            m = _REPORT_STEM_RE.match(md.stem)
            if not m:
                continue
            code = m.group("code").strip()
            rdate = m.group("date")
            key = code.lower()
            entry = found.setdefault(key, {
                "code": code,
                "latest_report_date": None,
                "latest_report": None,
                "report_count": 0,
            })
            entry["report_count"] += 1
            if entry["latest_report_date"] is None or rdate > entry["latest_report_date"]:
                entry["latest_report_date"] = rdate
                entry["latest_report"] = _rel(md, root)
    return found


def _sqlite_latest(db_path: Path) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    if not db_path.is_file():
        return None, f"database not found: {db_path}"
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            tables = {
                r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "analysis_history" not in tables:
                return {}, None
            cols = [r[1] for r in con.execute("PRAGMA table_info(analysis_history)")]
            if "code" not in cols:
                return {}, None
            date_col = next(
                (c for c in ("analysis_date", "created_at", "updated_at", "timestamp")
                 if c in cols),
                None,
            )
            if not date_col:
                return {}, None
            rows = con.execute(
                f"SELECT code, MAX({date_col}) FROM analysis_history "
                f"WHERE code IS NOT NULL AND code != '' GROUP BY code"
            ).fetchall()
            out: Dict[str, str] = {}
            for code, val in rows:
                d = _parse_date(val)
                out[str(code)] = d.isoformat() if d else str(val)[:19]
            return out, None
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def build_index(
    *,
    rules_dir: Path,
    report_dirs: List[Path],
    as_of: date,
    db_path: Optional[Path] = None,
    themes_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    entries: Dict[str, Dict[str, Any]] = {}

    def _canon(code: str) -> str:
        return str(code or "").strip().lower()

    t_dir = Path(themes_dir) if themes_dir is not None else (ROOT / "watchlist" / "themes")
    theme_files = find_theme_files(t_dir)
    theme_items: List[Dict[str, Any]] = []
    theme_errors: List[Dict[str, str]] = []
    for tf in theme_files:
        try:
            th = load_theme(tf)
            raw_file = str(th.get("theme_file") or "")
            if Path(raw_file).is_absolute():
                th["theme_file"] = _rel(Path(raw_file), ROOT)
            theme_items.append(th)
        except Exception as exc:  # noqa: BLE001
            theme_errors.append({"file": _rel(tf, ROOT), "error": str(exc)})
    themes_summary = summarize_themes(theme_items)
    themes_summary["file_count"] = len(theme_files)
    themes_summary["errors"] = theme_errors

    rule_count = 0
    for rule_file in find_rule_files(rules_dir):
        rule_count += 1
        try:
            rule = load_rule(rule_file)
        except Exception as exc:  # noqa: BLE001
            stem = rule_file.stem
            code = stem.split("_", 1)[0]
            key = _canon(code)
            entries[key] = {
                "code": code,
                "name": stem.split("_", 1)[1] if "_" in stem else code,
                "rule_file": _rel(rule_file, ROOT),
                "rule_version": None,
                "thesis_version": None,
                "thesis_created_at": None,
                "core_thesis": None,
                "red_lines_count": 0,
                "hypothesis_total": 0,
                "active_hypotheses": 0,
                "overdue_hypotheses": 0,
                "overdue_hypothesis_ids": [],
                "challenged_hypotheses": 0,
                "hypotheses": [],
                "rule_error": str(exc),
                "latest_report_date": None,
                "latest_report": None,
                "report_count": 0,
            }
            continue

        baseline = rule.get("thesis_baseline") or {}
        thesis_version = baseline.get("version", rule.get("rule_version"))
        hyps_out: List[Dict[str, Any]] = []
        active = overdue = challenged = 0
        overdue_ids: List[str] = []
        for h in rule.get("hypotheses") or []:
            status = str(h.get("status") or "active").strip().lower()
            due = _parse_date(h.get("next_review_date"))
            is_overdue = bool(status == "active" and due is not None and due < as_of)
            is_challenged = status in ("challenged", "falsified", "pending_verification")
            if status == "active":
                active += 1
            if is_overdue:
                overdue += 1
                overdue_ids.append(str(h.get("id")))
            if is_challenged:
                challenged += 1
            hyps_out.append({
                "id": h.get("id"),
                "status": status,
                "state": "overdue" if is_overdue else status,
                "next_review_date": h.get("next_review_date"),
                "overdue": is_overdue,
                "challenged": is_challenged,
                "statement": h.get("statement"),
            })
        key = _canon(rule["code"])
        entries[key] = {
            "code": rule["code"],
            "name": rule["name"],
            "rule_file": _rel(rule_file, ROOT),
            "rule_version": rule.get("rule_version"),
            "thesis_version": thesis_version,
            "thesis_created_at": baseline.get("created_at"),
            "core_thesis": baseline.get("core_thesis"),
            "red_lines_count": len(baseline.get("red_lines") or []),
            "hypothesis_total": len(hyps_out),
            "active_hypotheses": active,
            "overdue_hypotheses": overdue,
            "overdue_hypothesis_ids": overdue_ids,
            "challenged_hypotheses": challenged,
            "hypotheses": hyps_out,
            "rule_error": None,
            "latest_report_date": None,
            "latest_report": None,
            "report_count": 0,
        }

    reports = _scan_reports(report_dirs, ROOT)
    total_reports = sum(int(r.get("report_count") or 0) for r in reports.values())
    for key, rep in reports.items():
        if key not in entries:
            entries[key] = {
                "code": rep["code"],
                "name": rep["code"],
                "rule_file": None,
                "rule_version": None,
                "thesis_version": None,
                "thesis_created_at": None,
                "core_thesis": None,
                "red_lines_count": 0,
                "hypothesis_total": 0,
                "active_hypotheses": 0,
                "overdue_hypotheses": 0,
                "overdue_hypothesis_ids": [],
                "challenged_hypotheses": 0,
                "hypotheses": [],
                "rule_error": None,
                "latest_report_date": None,
                "latest_report": None,
                "report_count": 0,
            }
        entries[key]["latest_report_date"] = rep["latest_report_date"]
        entries[key]["latest_report"] = rep["latest_report"]
        entries[key]["report_count"] = rep["report_count"]

    sqlite_info: Dict[str, Any] = {"included": False, "path": None, "ok": None, "error": None}
    if db_path is not None:
        sqlite_info["included"] = True
        sqlite_info["path"] = str(db_path)
        latest_map, err = _sqlite_latest(db_path)
        sqlite_info["ok"] = err is None
        sqlite_info["error"] = err
        for key, entry in entries.items():
            entry["sqlite_latest_analysis_date"] = None
        if latest_map:
            for scode, sdate in latest_map.items():
                key = _canon(scode)
                if key in entries:
                    entries[key]["sqlite_latest_analysis_date"] = sdate
                else:
                    entries[key] = {
                        "code": scode,
                        "name": scode,
                        "rule_file": None,
                        "rule_version": None,
                        "thesis_version": None,
                        "thesis_created_at": None,
                        "core_thesis": None,
                        "red_lines_count": 0,
                        "hypothesis_total": 0,
                        "active_hypotheses": 0,
                        "overdue_hypotheses": 0,
                        "overdue_hypothesis_ids": [],
                        "challenged_hypotheses": 0,
                        "hypotheses": [],
                        "rule_error": None,
                        "latest_report_date": None,
                        "latest_report": None,
                        "report_count": 0,
                        "sqlite_latest_analysis_date": sdate,
                    }

    for entry in entries.values():
        raw_code = str(entry.get("code") or "")
        entry["themes"] = themes_summary["by_code"].get(
            raw_code, themes_summary["by_code"].get(_canon(raw_code), []),
        )

    codes = sorted(entries.values(), key=lambda e: str(e.get("code") or ""))
    return {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of_date": as_of.isoformat(),
        "rule_count": rule_count,
        "report_count": total_reports,
        "theme_count": len(theme_items),
        "count": len(codes),
        "codes": codes,
        "by_code": {str(e.get("code")): e for e in codes},
        "themes": themes_summary,
        "sqlite": sqlite_info,
    }


def render_brief(index: Dict[str, Any]) -> str:
    lines = [
        f"Research index · as_of {index.get('as_of_date')} · "
        f"{index.get('count')} code(s) · {index.get('rule_count')} rule(s)",
        "",
        f"{'code':<10} {'name':<12} {'thesis':<7} {'active':>6} {'overdue':>7} "
        f"{'latest_report':<14} rule/file",
    ]
    for e in index.get("codes") or []:
        lines.append(
            f"{str(e.get('code')):<10} {str(e.get('name'))[:12]:<12} "
            f"{str(e.get('thesis_version') or '—'):<7} "
            f"{e.get('active_hypotheses', 0):>6} {e.get('overdue_hypotheses', 0):>7} "
            f"{str(e.get('latest_report_date') or '—'):<14} "
            f"{e.get('rule_file') or '—'}"
        )
        if e.get("overdue_hypothesis_ids"):
            lines.append(f"           overdue: {', '.join(e['overdue_hypothesis_ids'])}")
        if e.get("rule_error"):
            lines.append(f"           rule_error: {e['rule_error']}")
        if e.get("themes"):
            lines.append(f"           themes: {', '.join(e['themes'])}")
    themes = index.get("themes") or {}
    if themes.get("count"):
        lines.append("")
        lines.append(
            f"Themes · {themes.get('count')} · shared exposure: "
            f"{len(themes.get('shared_exposure') or [])}"
        )
        for exp in themes.get("shared_exposure") or []:
            lines.append(
                f"  {exp.get('theme_id')}: {', '.join(exp.get('codes') or [])}"
                f"  ← {', '.join(exp.get('hypothesis_ids') or [])}"
            )
            if exp.get("note"):
                lines.append(f"    {exp.get('note')}")
        for err in themes.get("errors") or []:
            lines.append(f"  theme_error {err.get('file')}: {err.get('error')}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Index watch rules, hypotheses and reports.")
    ap.add_argument("--brief", action="store_true", help="人类可读表格（默认输出单行 JSON）")
    ap.add_argument("--as-of", dest="as_of", default=None, help="评估日期 YYYY-MM-DD")
    ap.add_argument("--rules-dir", dest="rules_dir", default=str(ROOT / "watchlist" / "rules"))
    ap.add_argument("--reports-dir", dest="reports_dir", default=str(ROOT / "watchlist" / "reports"))
    ap.add_argument("--research-dir", dest="research_dir", default=str(ROOT / "research_reports"))
    ap.add_argument("--themes-dir", dest="themes_dir", default=str(ROOT / "watchlist" / "themes"),
                    help="跨标的产业链主题目录（默认 watchlist/themes）")
    ap.add_argument("--db", default=None, help="可选 SQLite 路径（读取 analysis_history 最新日期）")
    ap.add_argument("--out", default=None, help="可选：将 JSON 写入文件")
    args = ap.parse_args(argv)

    as_of = _parse_date(args.as_of) or date.today()
    dirs = [Path(args.reports_dir)]
    research_dir = Path(args.research_dir)
    if research_dir.is_dir():
        dirs.append(research_dir)
    db_path = Path(args.db) if args.db else None
    index = build_index(
        rules_dir=Path(args.rules_dir),
        report_dirs=dirs,
        as_of=as_of,
        db_path=db_path,
        themes_dir=Path(args.themes_dir),
    )
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(
            json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
    if args.brief:
        print(render_brief(index))
    else:
        print(json.dumps(index, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
