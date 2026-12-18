# -*- coding: utf-8 -*-
"""Unified YAML rule engine for watchlist / thesis monitoring.

A watch rule file (``watchlist/rules/<code>_<name>.yaml``) holds:

- ``thesis_baseline``: immutable baseline v1 (``created_at``, ``core_thesis``
  <= 200 chars, ``red_lines``).
- ``hypotheses``: stable IDs (``H1`` / ``H2`` ...) with statement, evidence
  needed, check cadence, next review date, falsification condition, status.
- ``triggers``:
  - ``price_triggers``: T1 / T2 / T3 ...
  - ``invalidation``: hard exit / red-line trigger (INV)
  - ``fundamental_triggers``: announcement / catalyst / risk / negation keywords
  - ``quality_checks``: critical data slots that must be healthy

``evaluate_watch_rules`` is a pure function: it never fetches or writes.  It
normalizes either a ``bundle --profile watch`` payload or a legacy
stock-data bundle, evaluates every rule, and returns deterministic states:

``TRIGGERED`` / ``NOT_TRIGGERED`` / ``PENDING`` / ``PENDING_VERIFY`` / ``UNKNOWN``

Safety invariants:

- Missing critical data (chip / history / disclosure / quote ...) yields
  ``UNKNOWN``.  It is NEVER backfilled with hardcoded levels and NEVER treated
  as "no risk".
- Announcement keyword hits — especially clarification / denial wording — are
  ALWAYS ``PENDING_VERIFY`` and never auto-confirm orders or fundamentals.
- Active hypotheses whose ``next_review_date < as_of_date`` are marked
  ``overdue`` with a reason.
- ``needs_agent_review`` is True ONLY when a trigger hit, invalidation hit,
  announcement needs verification, a hypothesis is overdue/challenged, or
  critical data is degraded (``UNKNOWN``).  A quiet day returns False so
  callers can skip the daily LLM call.
"""

from __future__ import annotations

import copy
import hashlib
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:  # PyYAML is a project dependency; keep loader errors readable.
    import yaml  # type: ignore
except Exception:  # pragma: no cover - dependency guard
    yaml = None  # type: ignore

STATES = (
    "TRIGGERED", "NOT_TRIGGERED", "PENDING", "PENDING_VERIFY", "UNKNOWN",
)

HYPOTHESIS_ID_RE = re.compile(r"^H\d+$")
CORE_THESIS_MAX = 200

_REQUIRED_HYP_FIELDS = (
    "statement", "evidence_needed", "check_cadence",
    "next_review_date", "falsification_condition", "status",
)


# ---------------------------------------------------------------------------
# Small numeric / date helpers
# ---------------------------------------------------------------------------


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _fmt(v: Any, nd: int = 2) -> str:
    f = _num(v)
    return f"{f:.{nd}f}" if f is not None else "—"


def _date_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()[:10]


def _parse_date(value: Any) -> Optional[date]:
    s = _date_str(value)
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _resolve_as_of_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        parsed = _parse_date(value)
        if parsed is not None:
            return parsed
    return date.today()


def _norm_date_field(value: Any) -> str:
    d = _parse_date(value)
    return d.isoformat() if d else _date_str(value)


# ---------------------------------------------------------------------------
# Rule loading / validation
# ---------------------------------------------------------------------------


def validate_rule_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a rule document and return a normalized deep copy.

    Raises ``ValueError`` with an actionable message when required schema
    pieces are missing or malformed.
    """
    if not isinstance(doc, dict):
        raise ValueError("rule document must be a mapping")

    out = copy.deepcopy(doc)
    for key in ("code", "name", "rule_version", "thesis_baseline",
                "hypotheses", "triggers"):
        if key not in out or out[key] in (None, ""):
            raise ValueError(f"rule missing required field: {key}")

    out["code"] = str(out["code"]).strip()
    out["name"] = str(out["name"]).strip()
    if not out["code"]:
        raise ValueError("rule code must be non-empty")
    if not out["name"]:
        raise ValueError("rule name must be non-empty")

    baseline = out["thesis_baseline"]
    if not isinstance(baseline, dict):
        raise ValueError("thesis_baseline must be a mapping")
    core = str(baseline.get("core_thesis") or "").strip()
    if not core:
        raise ValueError("thesis_baseline.core_thesis is required")
    if len(core) > CORE_THESIS_MAX:
        raise ValueError(
            f"thesis_baseline.core_thesis too long: {len(core)} chars > {CORE_THESIS_MAX}"
        )
    baseline["core_thesis"] = core
    if not baseline.get("created_at"):
        raise ValueError("thesis_baseline.created_at is required")
    baseline["created_at"] = _norm_date_field(baseline.get("created_at"))
    red_lines = baseline.get("red_lines")
    if not isinstance(red_lines, list):
        raise ValueError("thesis_baseline.red_lines must be a list")
    baseline.setdefault("version", 1)

    hypotheses = out["hypotheses"]
    if not isinstance(hypotheses, list):
        raise ValueError("hypotheses must be a list")
    seen_ids = set()
    for idx, hyp in enumerate(hypotheses):
        if not isinstance(hyp, dict):
            raise ValueError(f"hypotheses[{idx}] must be a mapping")
        hid = str(hyp.get("id") or "").strip()
        if not HYPOTHESIS_ID_RE.match(hid):
            raise ValueError(
                f"hypotheses[{idx}].id must look like H1/H2/... (got {hid!r})"
            )
        if hid in seen_ids:
            raise ValueError(f"duplicate hypothesis id: {hid}")
        seen_ids.add(hid)
        for field in _REQUIRED_HYP_FIELDS:
            if not str(hyp.get(field) or "").strip():
                raise ValueError(f"hypothesis {hid} missing required field: {field}")
        hyp["id"] = hid
        hyp["next_review_date"] = _norm_date_field(hyp.get("next_review_date"))
        if not _parse_date(hyp["next_review_date"]):
            raise ValueError(
                f"hypothesis {hid}.next_review_date must be YYYY-MM-DD "
                f"(got {hyp.get('next_review_date')!r})"
            )
        hyp["status"] = str(hyp.get("status")).strip().lower()

    triggers = out["triggers"]
    if not isinstance(triggers, dict):
        raise ValueError("triggers must be a mapping")
    price_triggers = triggers.get("price_triggers")
    if not isinstance(price_triggers, list) or not price_triggers:
        raise ValueError("triggers.price_triggers must be a non-empty list")
    seen_tids = set()
    for idx, trig in enumerate(price_triggers):
        if not isinstance(trig, dict):
            raise ValueError(f"price_triggers[{idx}] must be a mapping")
        tid = str(trig.get("id") or "").strip()
        if not tid:
            raise ValueError(f"price_triggers[{idx}].id is required")
        if tid in seen_tids:
            raise ValueError(f"duplicate trigger id: {tid}")
        seen_tids.add(tid)
        if not str(trig.get("type") or "").strip():
            raise ValueError(f"price trigger {tid} missing type")
        trig["id"] = tid
        trig["label"] = str(trig.get("label") or tid)
        if not isinstance(trig.get("params"), dict):
            trig["params"] = {}

    invalidation = triggers.get("invalidation")
    if not isinstance(invalidation, dict):
        raise ValueError("triggers.invalidation must be a mapping")
    inv_id = str(invalidation.get("id") or "INV").strip()
    if not str(invalidation.get("type") or "").strip():
        raise ValueError("triggers.invalidation.type is required")
    invalidation["id"] = inv_id
    invalidation["label"] = str(invalidation.get("label") or inv_id)
    if not isinstance(invalidation.get("params"), dict):
        invalidation["params"] = {}

    fundamental = triggers.get("fundamental_triggers")
    if not isinstance(fundamental, dict):
        raise ValueError("triggers.fundamental_triggers must be a mapping")
    for k in ("catalyst_keywords", "risk_keywords", "negation_keywords"):
        vals = fundamental.get(k, [])
        if not isinstance(vals, list):
            raise ValueError(f"fundamental_triggers.{k} must be a list")
        fundamental[k] = [str(x) for x in vals if str(x).strip()]

    quality = triggers.get("quality_checks")
    if not isinstance(quality, dict):
        raise ValueError("triggers.quality_checks must be a mapping")
    slots = quality.get("critical_slots", [])
    if not isinstance(slots, list):
        raise ValueError("quality_checks.critical_slots must be a list")
    quality["critical_slots"] = [str(x) for x in slots if str(x).strip()]

    return out


def load_rule(path: str | Path) -> Dict[str, Any]:
    """Load + validate a watch rule YAML file."""
    if yaml is None:
        raise RuntimeError("PyYAML is not installed; cannot load watch rules")
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"watch rule file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"failed to parse YAML rule {p}: {exc}") from exc
    return validate_rule_doc(raw)


# Friendly aliases used by callers / docs.
load_rule_file = load_rule
load_watch_rule = load_rule


def find_rule_files(rules_dir: str | Path) -> List[Path]:
    p = Path(rules_dir)
    if not p.is_dir():
        return []
    return sorted(
        f for f in p.iterdir()
        if f.is_file() and f.suffix.lower() in (".yaml", ".yml")
    )


# ---------------------------------------------------------------------------
# Cross-stock industry-chain themes (watchlist/themes/*.yaml)
# ---------------------------------------------------------------------------

_THEME_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_LINKED_HYP_RE = re.compile(r"^[A-Za-z0-9._-]+:[A-Za-z0-9._-]+$")


def find_theme_files(themes_dir: str | Path) -> List[Path]:
    p = Path(themes_dir)
    if not p.is_dir():
        return []
    return sorted(
        f for f in p.iterdir()
        if f.is_file() and f.suffix.lower() in (".yaml", ".yml")
    )


def validate_theme_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a cross-stock industry theme YAML and return a deep copy."""
    if not isinstance(doc, dict):
        raise ValueError("theme document must be a mapping")
    out = copy.deepcopy(doc)
    for key in ("theme_id", "name", "linked_codes", "shared_hypotheses"):
        if key not in out or out[key] in (None, "", []):
            raise ValueError(f"theme missing required field: {key}")
    theme_id = str(out["theme_id"]).strip()
    if not _THEME_ID_RE.match(theme_id):
        raise ValueError(f"theme_id must match {_THEME_ID_RE.pattern} (got {theme_id!r})")
    out["theme_id"] = theme_id
    out["name"] = str(out["name"]).strip()
    if not out["name"]:
        raise ValueError("theme name must be non-empty")
    out["description"] = str(out.get("description") or "").strip()
    out["concentration_note"] = str(out.get("concentration_note") or "").strip()

    raw_codes = out["linked_codes"]
    if not isinstance(raw_codes, list) or not raw_codes:
        raise ValueError("theme linked_codes must be a non-empty list")
    linked_codes: List[str] = []
    for c in raw_codes:
        s = str(c or "").strip()
        if not s:
            continue
        if s not in linked_codes:
            linked_codes.append(s)
    if not linked_codes:
        raise ValueError("theme linked_codes has no valid entries")
    out["linked_codes"] = linked_codes
    code_set = set(linked_codes)

    stocks = out.get("linked_stocks") or []
    if not isinstance(stocks, list):
        raise ValueError("theme linked_stocks must be a list")
    norm_stocks: List[Dict[str, Any]] = []
    for idx, st in enumerate(stocks):
        if not isinstance(st, dict):
            raise ValueError(f"linked_stocks[{idx}] must be a mapping")
        c = str(st.get("code") or "").strip()
        if not c:
            raise ValueError(f"linked_stocks[{idx}].code is required")
        entry = dict(st)
        entry["code"] = c
        norm_stocks.append(entry)
    out["linked_stocks"] = norm_stocks

    indicators = out.get("leading_indicators") or []
    if not isinstance(indicators, list):
        raise ValueError("theme leading_indicators must be a list")
    norm_ind: List[Dict[str, Any]] = []
    for idx, ind in enumerate(indicators):
        if not isinstance(ind, dict):
            raise ValueError(f"leading_indicators[{idx}] must be a mapping")
        c = str(ind.get("code") or "").strip()
        if not c:
            raise ValueError(f"leading_indicators[{idx}].code is required")
        entry = dict(ind)
        entry["code"] = c
        norm_ind.append(entry)
    out["leading_indicators"] = norm_ind

    hyps = out["shared_hypotheses"]
    if not isinstance(hyps, list) or not hyps:
        raise ValueError("theme shared_hypotheses must be a non-empty list")
    seen_ids = set()
    norm_hyps: List[Dict[str, Any]] = []
    for idx, h in enumerate(hyps):
        if not isinstance(h, dict):
            raise ValueError(f"shared_hypotheses[{idx}] must be a mapping")
        hid = str(h.get("id") or "").strip()
        if not hid:
            raise ValueError(f"shared_hypotheses[{idx}].id is required")
        if hid in seen_ids:
            raise ValueError(f"duplicate theme hypothesis id: {hid}")
        seen_ids.add(hid)
        statement = str(h.get("statement") or "").strip()
        if not statement:
            raise ValueError(f"theme hypothesis {hid} missing statement")
        evidence = h.get("observable_evidence")
        if not isinstance(evidence, list) or not [e for e in evidence if str(e).strip()]:
            raise ValueError(
                f"theme hypothesis {hid} requires non-empty observable_evidence list"
            )
        links = h.get("linked_hypotheses")
        if not isinstance(links, list) or not links:
            raise ValueError(
                f"theme hypothesis {hid} requires non-empty linked_hypotheses list"
            )
        norm_links: List[str] = []
        for link in links:
            token = str(link or "").strip()
            if not _LINKED_HYP_RE.match(token):
                raise ValueError(
                    f"theme hypothesis {hid} linked_hypotheses entry {token!r} "
                    "must look like '<code>:<Hn|metric>'"
                )
            code_part = token.split(":", 1)[0]
            if code_part not in code_set:
                raise ValueError(
                    f"theme hypothesis {hid} links {token!r} but {code_part!r} "
                    "is not in linked_codes"
                )
            norm_links.append(token)
        cadence = str(h.get("check_cadence") or "").strip()
        if not cadence:
            raise ValueError(f"theme hypothesis {hid} missing check_cadence")
        due = _parse_date(h.get("next_review_date"))
        if due is None:
            raise ValueError(
                f"theme hypothesis {hid}.next_review_date must be YYYY-MM-DD"
            )
        falsifier = str(h.get("falsification_condition") or "").strip()
        if not falsifier:
            raise ValueError(f"theme hypothesis {hid} missing falsification_condition")
        status = str(h.get("status") or "").strip().lower()
        if not status:
            raise ValueError(f"theme hypothesis {hid} missing status")
        norm_hyps.append({
            **h,
            "id": hid,
            "statement": statement,
            "observable_evidence": [str(e).strip() for e in evidence if str(e).strip()],
            "linked_hypotheses": norm_links,
            "check_cadence": cadence,
            "next_review_date": due.isoformat(),
            "falsification_condition": falsifier,
            "status": status,
        })
    out["shared_hypotheses"] = norm_hyps
    return out


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _rel_path(path: Path, root: Optional[Path] = None) -> str:
    base = root or _repo_root()
    try:
        return str(path.resolve().relative_to(base.resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def load_theme(path: str | Path) -> Dict[str, Any]:
    """Load + validate a single ``watchlist/themes/*.yaml`` file."""
    if yaml is None:
        raise RuntimeError("PyYAML is not installed; cannot load theme YAML")
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"theme file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"failed to parse theme YAML {p}: {exc}") from exc
    theme = validate_theme_doc(raw)
    theme["theme_file"] = _rel_path(p)
    return theme


def load_themes(themes_dir: Optional[str | Path] = None) -> List[Dict[str, Any]]:
    """Load all theme YAML files in ``watchlist/themes`` (sorted by filename)."""
    d = Path(themes_dir) if themes_dir is not None else _repo_root() / "watchlist" / "themes"
    return [load_theme(f) for f in find_theme_files(d)]


def summarize_themes(themes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Build the theme / implicit-concentration summary used by research_index."""
    normalized: List[Dict[str, Any]] = []
    for t in themes or []:
        normalized.append(validate_theme_doc(t) if "theme_file" not in t else t)
    items: List[Dict[str, Any]] = []
    by_code: Dict[str, List[str]] = {}
    shared_hyp_rows: List[Dict[str, Any]] = []
    shared_exposure: List[Dict[str, Any]] = []
    for t in normalized:
        tid = t["theme_id"]
        codes = list(t.get("linked_codes") or [])
        for c in codes:
            bucket = by_code.setdefault(c, [])
            if tid not in bucket:
                bucket.append(tid)
        item = {
            "theme_id": tid,
            "name": t.get("name"),
            "file": t.get("theme_file") or t.get("file"),
            "description": t.get("description") or "",
            "linked_codes": codes,
            "linked_stocks": list(t.get("linked_stocks") or []),
            "leading_indicators": list(t.get("leading_indicators") or []),
            "cross_validation_playbook": list(t.get("cross_validation_playbook") or []),
            "concentration_note": t.get("concentration_note") or "",
            "shared_hypotheses": copy.deepcopy(list(t.get("shared_hypotheses") or [])),
        }
        items.append(item)

        all_tokens: List[str] = []
        hyp_ids: List[str] = []
        for h in item["shared_hypotheses"]:
            hyp_ids.append(h["id"])
            for tok in h.get("linked_hypotheses") or []:
                if tok not in all_tokens:
                    all_tokens.append(tok)
                code_part = tok.split(":", 1)[0]
                bucket = by_code.setdefault(code_part, [])
                if tid not in bucket:
                    bucket.append(tid)
            shared_hyp_rows.append({
                "theme_id": tid,
                "theme_name": t.get("name"),
                "id": h["id"],
                "statement": h.get("statement"),
                "linked_hypotheses": list(h.get("linked_hypotheses") or []),
                "linked_codes": sorted({tok.split(":", 1)[0] for tok in h.get("linked_hypotheses") or []}),
                "observable_evidence": list(h.get("observable_evidence") or []),
                "check_cadence": h.get("check_cadence"),
                "next_review_date": h.get("next_review_date"),
                "falsification_condition": h.get("falsification_condition"),
                "status": h.get("status"),
            })

        if len(codes) >= 2 or len({tok.split(":", 1)[0] for tok in all_tokens}) >= 2:
            shared_exposure.append({
                "theme_id": tid,
                "name": t.get("name"),
                "codes": codes,
                "linked_hypotheses": all_tokens,
                "hypothesis_ids": hyp_ids,
                "note": t.get("concentration_note") or (
                    f"{', '.join(codes)} 共享同一产业链主题 {tid}，"
                    "不要把它们当作彼此独立的分散化押注。"
                ),
            })

    return {
        "count": len(items),
        "items": items,
        "by_code": {k: by_code[k] for k in sorted(by_code)},
        "shared_hypotheses": shared_hyp_rows,
        "shared_exposure": shared_exposure,
        "implicit_concentration": {
            "shared_theme_count": len(shared_exposure),
            "theme_ids": [e["theme_id"] for e in shared_exposure],
            "codes_by_theme": {e["theme_id"]: e["codes"] for e in shared_exposure},
            "by_code": {k: by_code[k] for k in sorted(by_code)},
        },
    }


# ---------------------------------------------------------------------------
# Bundle normalization
# ---------------------------------------------------------------------------


def _first_result_container(bundle_result: Any) -> Dict[str, Any]:
    if not isinstance(bundle_result, dict):
        return {}
    results = bundle_result.get("results")
    if isinstance(results, list) and results:
        for item in results:
            if isinstance(item, dict):
                return item
    return bundle_result


def _normalize_bundle(bundle_result: Any) -> Dict[str, Any]:
    """Return ``{code, slots, slot_meta, sufficiency, as_of, raw}``."""
    outer = bundle_result if isinstance(bundle_result, dict) else {}
    container = _first_result_container(bundle_result)

    slots: Dict[str, Any] = {}
    if isinstance(container.get("slots"), dict):
        slots.update(container["slots"])
    for name in (
        "quote", "history", "trend", "chip", "disclosure", "sentiment",
        "capital_flow", "voice", "benchmark", "quality_screen", "valuation",
    ):
        if name not in slots and name in container:
            slots[name] = container[name]
        elif name not in slots and name in outer and name != "results":
            slots[name] = outer[name]
    return {
        "code": container.get("code") or outer.get("code"),
        "slots": slots,
        "slot_meta": container.get("slot_meta") or outer.get("slot_meta") or {},
        "sufficiency": container.get("sufficiency") or outer.get("sufficiency"),
        "as_of": outer.get("as_of") or container.get("as_of"),
    }


def _extract_history_rows(history: Any) -> List[Dict[str, Any]]:
    if not isinstance(history, dict):
        return []
    if history.get("error"):
        return []
    data = history.get("data")
    if not isinstance(data, list) and isinstance(history.get("result"), dict):
        data = history["result"].get("data")
    if not isinstance(data, list):
        return []
    rows: List[Dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        close = _num(item.get("close"))
        if close is None:
            continue
        rows.append({
            "date": str(item.get("date") or item.get("trade_date") or ""),
            "open": _num(item.get("open")),
            "high": _num(item.get("high")),
            "low": _num(item.get("low")),
            "close": close,
            "volume": _num(item.get("volume")),
        })
    if rows and all(r["date"] for r in rows):
        rows.sort(key=lambda r: r["date"])
        dedup: List[Dict[str, Any]] = []
        for r in rows:
            if dedup and dedup[-1]["date"] == r["date"]:
                dedup[-1] = r
            else:
                dedup.append(r)
        rows = dedup
    return rows


def _disclosure_items(disclosure: Any) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    """Return ``(items, error_reason)``; error_reason is not None on failure."""
    if not isinstance(disclosure, dict) or not disclosure:
        return None, "公告数据缺失"
    if disclosure.get("_error"):
        return None, f"公告拉取失败: {disclosure.get('_error')}"
    if disclosure.get("error"):
        return None, f"公告拉取失败: {disclosure.get('error')}"
    if disclosure.get("ok") is False:
        errs = disclosure.get("errors")
        detail = ""
        if isinstance(errs, list) and errs and isinstance(errs[0], dict):
            detail = str(errs[0].get("message") or errs[0].get("code") or "")
        return None, f"公告拉取失败{(': ' + detail) if detail else ''}"
    result = disclosure.get("result")
    if isinstance(result, dict):
        if result.get("error"):
            return None, f"公告拉取失败: {result.get('error')}"
        items = result.get("items")
        if not isinstance(items, list):
            return None, "公告 result.items 缺失"
        return [it for it in items if isinstance(it, dict)], None
    if not isinstance(disclosure.get("items"), list):
        return None, "公告 items 缺失"
    return [it for it in disclosure["items"] if isinstance(it, dict)], None


def _resolve_chip(chip: Any, chip_cache: Any) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """Return ``(chip_dict, source, stale_date)``; source in live/cache/missing."""
    if isinstance(chip, dict) and not chip.get("error"):
        if _num(chip.get("cost_90_low")) is not None:
            src = str(chip.get("source") or "eastmoney")
            return chip, "live", None
    if isinstance(chip_cache, dict) and _num(chip_cache.get("cost_90_low")) is not None:
        return chip_cache, "cache", _date_str(chip_cache.get("date")) or None
    return {}, "missing", None


def _slot_meta_status(meta: Any, slot: str) -> Optional[str]:
    if not isinstance(meta, dict):
        return None
    entry = meta.get(slot)
    if isinstance(entry, dict):
        s = entry.get("status")
        return str(s) if s else None
    return None


def _build_context(
    rule_doc: Dict[str, Any],
    bundle_result: Any,
    chip_cache: Any = None,
) -> Dict[str, Any]:
    norm = _normalize_bundle(bundle_result)
    slots = norm["slots"]
    meta = norm["slot_meta"]

    quote_raw = slots.get("quote") if isinstance(slots.get("quote"), dict) else {}
    if quote_raw.get("error"):
        quote_raw = {}
    trend_raw = slots.get("trend") if isinstance(slots.get("trend"), dict) else {}
    if trend_raw.get("error"):
        trend_raw = {}
    chip_raw, chip_source, chip_stale = _resolve_chip(slots.get("chip"), chip_cache)
    rows = _extract_history_rows(slots.get("history"))
    closes = [r["close"] for r in rows]

    price = _num(quote_raw.get("price"))
    floor = _num(chip_raw.get("cost_90_low"))
    ma_values = {
        "ma5": _num(trend_raw.get("ma5")),
        "ma10": _num(trend_raw.get("ma10")),
        "ma20": _num(trend_raw.get("ma20")),
        "ma60": _num(trend_raw.get("ma60")),
        "ma120": _num(trend_raw.get("ma120")),
        "avg_cost": _num(chip_raw.get("avg_cost")),
        "cost_90_low": floor,
        "cost_70_low": _num(chip_raw.get("cost_70_low")),
    }
    return {
        "rule": rule_doc,
        "norm": norm,
        "slots": slots,
        "slot_meta": meta,
        "quote": quote_raw,
        "trend": trend_raw,
        "chip": chip_raw,
        "chip_source": chip_source,
        "chip_stale_date": chip_stale,
        "rows": rows,
        "closes": closes,
        "price": price,
        "open": _num(quote_raw.get("open")),
        "low": _num(quote_raw.get("low")),
        "pre_close": _num(quote_raw.get("pre_close")),
        "quote_vr": _num(quote_raw.get("volume_ratio")),
        "vr5": _num(trend_raw.get("volume_ratio_5d")),
        "rsi6": _num(trend_raw.get("rsi6")) if _num(trend_raw.get("rsi6")) is not None
                else _num(trend_raw.get("rsi_6")),
        "ma": ma_values,
        "walls": {
            k: v for k, v in {
                **ma_values,
                "ma20": ma_values.get("ma20"),
                "ma60": ma_values.get("ma60"),
                "avg_cost": ma_values.get("avg_cost"),
                "cost_90_low": floor,
            }.items() if v is not None
        },
        "floor": floor,
    }


# ---------------------------------------------------------------------------
# Price / technical trigger primitives
# ---------------------------------------------------------------------------


def _ev_chip_floor_pullback(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    floor = ctx["floor"]
    price, low, open_, rsi6 = ctx["price"], ctx["low"], ctx["open"], ctx["rsi6"]
    near_pct = float(p.get("near_pct", 0.015))
    hold_pct = float(p.get("hold_pct", 0.01))
    oversold = float(p.get("rsi_oversold", 20))
    near_level = floor * (1 + near_pct) if floor is not None else None
    threshold = f"价≤{_fmt(near_level)} 且 守{_fmt(floor)} 且 收阳/RSI6<{oversold:g}"
    cur_base = f"价{_fmt(price)} 低{_fmt(low)} 阳={price >= open_ if _num(open_) is not None and _num(price) is not None else '—'} RSI6={_fmt(rsi6, 1)}"
    if floor is None or price is None:
        return "UNKNOWN", threshold, cur_base, "筹码底 / 现价缺失，不能判断是否进入筹码底企稳区"
    if low is None or (open_ is None and rsi6 is None):
        return "UNKNOWN", threshold, cur_base, "当日低点 / 开盘价 / RSI6 缺失，无法判断是否止跌"
    near_floor = price <= near_level
    holds = low >= floor * (1 - hold_pct)
    is_yang = open_ is not None and price >= open_
    stop_falling = bool(is_yang or (rsi6 is not None and rsi6 < oversold))
    if near_floor and holds and stop_falling:
        return "TRIGGERED", threshold, cur_base, None
    if near_floor:
        reasons = []
        if not holds:
            reasons.append(f"低点跌破筹码底 {_fmt(floor)}")
        if not stop_falling:
            reasons.append("未收阳且 RSI6 未到超卖")
        return "PENDING", threshold, cur_base, "；".join(reasons) or "等待企稳确认"
    return "NOT_TRIGGERED", threshold, cur_base, None


def _ev_ma_reclaim_consecutive(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    window = int(p.get("ma_window", 60))
    consec = max(1, int(p.get("consecutive", 2)))
    vol_min = float(p.get("volume_ratio_min", 1.0))
    threshold = f"收盘>MA{window}(连续{consec}日) 且 量比5d≥{vol_min:g}"
    rows, closes, vr5 = ctx["rows"], ctx["closes"], ctx["vr5"]
    need = window + consec - 1
    if len(closes) < need:
        have = len(closes)
        cur = f"历史不足({have}<{need}日)"
        reason = (
            f"历史收盘序列不足({have}<{need}),无法确认连续{consec}日收盘站上MA{window}"
        )
        return "UNKNOWN", threshold, cur, reason

    days = []
    n = len(closes)
    for k in range(consec):
        idx = n - consec + k
        ma = sum(closes[idx - window + 1: idx + 1]) / float(window)
        c = closes[idx]
        dates = rows[idx]["date"] if idx < len(rows) else ""
        days.append({
            "date": dates or f"#{idx + 1}", "close": c, "ma": ma, "above": c > ma,
        })
    last = days[-1]
    prev = days[-2] if len(days) > 1 else None
    cur = (
        f"收 {_fmt(prev['close']) if prev else '—'}/{_fmt(last['close'])} vs MA{window} "
        f"{_fmt(prev['ma']) if prev else '—'}/{_fmt(last['ma'])} | 量比5d {_fmt(vr5, 2)}"
    )
    all_above = all(d["above"] for d in days)
    if all_above:
        if vr5 is None:
            return (
                "UNKNOWN", threshold, cur,
                f"连续{consec}日收盘站上MA{window},但量比5d缺失,无法确认放量",
            )
        if vr5 >= vol_min:
            return "TRIGGERED", threshold, cur, None
        return (
            "PENDING", threshold, cur,
            f"连续{consec}日站上MA{window}但量比5d {vr5:.2f} < {vol_min:g}",
        )
    if last["above"]:
        prev_txt = (
            f"前一日({prev['date']})未站上"
            if prev is not None else "未满足连续确认"
        )
        return (
            "PENDING", threshold, cur,
            f"仅最近1日({last['date']})收盘站上MA{window},{prev_txt}",
        )
    return (
        "NOT_TRIGGERED", threshold, cur,
        f"最近收盘({last['date']})仍在MA{window}下方",
    )


def _ev_breakout_above_wall(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    wall_keys = p.get("walls") or ["ma20", "avg_cost"]
    vol_min = float(p.get("volume_ratio_min", 1.0))
    price, vr5 = ctx["price"], ctx["vr5"]
    vals = [
        ctx["ma"].get(k) for k in wall_keys
        if _num(ctx["ma"].get(k)) is not None
    ]
    wall = max(vals) if vals else None
    threshold = f"收盘>{_fmt(wall)} 且 量比5d≥{vol_min:g}"
    cur = f"价{_fmt(price)} vs 墙 {_fmt(wall)}"
    if wall is None or price is None:
        return "UNKNOWN", threshold, cur, "反转墙（MA20/筹码成本线）或现价缺失，无法确认突破"
    if vr5 is None:
        return "UNKNOWN", threshold, cur + " | 量比5d缺失", "量比5d缺失，无法确认放量突破"
    if price > wall and vr5 >= vol_min:
        return "TRIGGERED", threshold, cur, None
    if price > wall:
        return "PENDING", threshold, cur, f"站上墙但量比5d {vr5:.2f} < {vol_min:g}"
    return "NOT_TRIGGERED", threshold, cur, None


def _ev_price_band_ma_reclaim(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    band = p.get("band") or []
    ma_key = str(p.get("ma", "ma5"))
    n_days = max(1, int(p.get("no_new_low_days", 5)))
    price = ctx["price"]
    threshold = f"价{band[0] if len(band) == 2 else '?'}–{band[1] if len(band) == 2 else '?'} 且 收盘>{ma_key} 且 不创新低({n_days}d)"
    cur = f"价{_fmt(price)} vs {ma_key} {_fmt(ctx['ma'].get(ma_key))}"
    if price is None or len(band) != 2:
        return "UNKNOWN", threshold, cur, "现价或价格区间缺失"
    lo, hi = float(band[0]), float(band[1])
    ma_val = _num(ctx["ma"].get(ma_key))
    if ma_val is None:
        return "UNKNOWN", threshold, cur, f"{ma_key} 缺失，无法确认站回均线"
    rows = ctx["rows"]
    not_new_low: Optional[bool] = None
    if rows and len(rows) >= n_days + 1 and all(
        r["low"] is not None for r in rows[-(n_days + 1):]
    ):
        latest_low = rows[-1]["low"]
        prior_lows = [r["low"] for r in rows[-(n_days + 1):-1]]
        not_new_low = latest_low >= min(prior_lows)
        cur += f" 低{_fmt(latest_low)} vs 前{n_days}日低{_fmt(min(prior_lows))}"
    elif len(ctx["closes"]) >= 2:
        not_new_low = ctx["closes"][-1] >= ctx["closes"][-2]
        cur += f" 收{_fmt(ctx['closes'][-2])}/{_fmt(ctx['closes'][-1])}"
    else:
        return "UNKNOWN", threshold, cur, "历史不足，无法确认不再创新低"

    in_band = lo <= price <= hi
    above_ma = price > ma_val
    if in_band and above_ma and not_new_low:
        return "TRIGGERED", threshold, cur, None
    if in_band:
        reasons = []
        if not above_ma:
            reasons.append(f"收盘未站上{ma_key} {_fmt(ma_val)}")
        if not not_new_low:
            reasons.append(f"仍在创{n_days}日新低")
        return "PENDING", threshold, cur, "；".join(reasons)
    return "NOT_TRIGGERED", threshold, cur, None


def _ev_price_band_volume_contraction(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    band = p.get("band") or []
    max_vr = float(p.get("max_volume_ratio_5d", 0.7))
    floor = _num(p.get("floor"))
    price, vr5 = ctx["price"], ctx["vr5"]
    threshold = (
        f"价{band[0] if len(band) == 2 else '?'}–{band[1] if len(band) == 2 else '?'} "
        f"且 量比5d≤{max_vr:g}"
        + (f" 且 价>{_fmt(floor)}" if floor is not None else "")
    )
    cur = f"价{_fmt(price)} | 量比5d {_fmt(vr5, 2)}"
    if price is None or len(band) != 2:
        return "UNKNOWN", threshold, cur, "现价或价格区间缺失"
    lo, hi = float(band[0]), float(band[1])
    in_band = lo <= price <= hi
    if not in_band:
        return "NOT_TRIGGERED", threshold, cur, None
    if floor is not None and price <= floor:
        return "NOT_TRIGGERED", threshold, cur, f"已跌破生死线 {_fmt(floor)}"
    if vr5 is None:
        return "UNKNOWN", threshold, cur, "量比5d缺失，无法确认缩量企稳"
    if vr5 <= max_vr:
        return "TRIGGERED", threshold, cur, None
    return (
        "PENDING", threshold, cur,
        f"价格进入区间但缩量不够（量比5d {vr5:.2f} > {max_vr:g}）",
    )


def _ev_breakout_threshold(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    threshold_val = _num(p.get("threshold"))
    vol_min = float(p.get("volume_ratio_min", 1.5))
    price = ctx["price"]
    vol = ctx["quote_vr"] if ctx["quote_vr"] is not None else ctx["vr5"]
    threshold = f"收盘>{_fmt(threshold_val)} 且 量比≥{vol_min:g}"
    cur = f"价{_fmt(price)} | 量比 {_fmt(vol, 2)}"
    if price is None or threshold_val is None:
        return "UNKNOWN", threshold, cur, "现价或突破阈值缺失"
    if price > threshold_val:
        if vol is None:
            return "UNKNOWN", threshold, cur, "价格已突破阈值但量比缺失，无法确认放量"
        if vol >= vol_min:
            return "TRIGGERED", threshold, cur, None
        return "PENDING", threshold, cur, f"价格突破但量比 {vol:.2f} < {vol_min:g}"
    return "NOT_TRIGGERED", threshold, cur, None


def _ev_price_below(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    threshold_val = _num(p.get("threshold"))
    price = ctx["price"]
    threshold = f"收盘<{_fmt(threshold_val)}"
    cur = f"现价{_fmt(price)}"
    if price is None or threshold_val is None:
        return "UNKNOWN", threshold, cur, "现价或阈值缺失，无法判断是否跌破"
    if price < threshold_val:
        return "TRIGGERED", threshold, cur, None
    return "NOT_TRIGGERED", threshold, cur, None


def _ev_volume_breakdown_floor(trig: Dict[str, Any], p: Dict[str, Any], ctx: Dict[str, Any]):
    vol_threshold = float(p.get("volume_ratio_threshold", 1.5))
    floor, price, vr5 = ctx["floor"], ctx["price"], ctx["vr5"]
    threshold = f"收盘<{_fmt(floor)} 且 量比5d>{vol_threshold:g}"
    cur = f"价{_fmt(price)} | 量比5d {_fmt(vr5, 2)}"
    if floor is None or price is None:
        return "UNKNOWN", threshold, cur, "筹码底 / 现价缺失，无法判断是否放量破底"
    if price >= floor:
        return "NOT_TRIGGERED", threshold, cur, None
    if vr5 is None:
        return "UNKNOWN", threshold, cur, "收盘已跌破筹码底，但量比5d缺失，无法确认是否放量"
    if vr5 > vol_threshold:
        return "TRIGGERED", threshold, cur, None
    return "NOT_TRIGGERED", threshold, cur, f"收盘跌破筹码底但量比5d {vr5:.2f} ≤ {vol_threshold:g}"


_TRIGGER_EVALUATORS = {
    "chip_floor_pullback": _ev_chip_floor_pullback,
    "ma_reclaim_consecutive": _ev_ma_reclaim_consecutive,
    "breakout_above_wall": _ev_breakout_above_wall,
    "price_band_ma_reclaim": _ev_price_band_ma_reclaim,
    "price_band_volume_contraction": _ev_price_band_volume_contraction,
    "breakout_threshold": _ev_breakout_threshold,
    "price_below": _ev_price_below,
    "volume_breakdown_floor": _ev_volume_breakdown_floor,
}


def _evaluate_trigger(trigger: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    tid = str(trigger.get("id") or "?")
    label = str(trigger.get("label") or tid)
    ttype = str(trigger.get("type") or "")
    params = trigger.get("params") if isinstance(trigger.get("params"), dict) else {}
    if trigger.get("enabled", True) is False:
        return {
            "id": tid, "label": label, "type": ttype,
            "state": "NOT_TRIGGERED", "threshold": str(trigger.get("threshold") or ""),
            "current": "disabled", "reason": "规则已禁用（enabled: false）",
        }
    fn = _TRIGGER_EVALUATORS.get(ttype)
    if fn is None:
        return {
            "id": tid, "label": label, "type": ttype,
            "state": "UNKNOWN", "threshold": str(trigger.get("threshold") or ttype),
            "current": "—", "reason": f"不支持的触发器类型: {ttype}",
        }
    try:
        state, threshold, current, reason = fn(trigger, params, ctx)
        if state not in STATES:
            state = "UNKNOWN"
    except Exception as exc:  # noqa: BLE001
        state, threshold, current, reason = (
            "UNKNOWN", str(trigger.get("threshold") or ttype), "—",
            f"触发器评估异常: {type(exc).__name__}: {exc}",
        )
    if not threshold:
        threshold = str(trigger.get("threshold") or ttype)
    return {
        "id": tid, "label": label, "type": ttype,
        "state": state, "threshold": threshold,
        "current": current, "reason": reason,
    }


# ---------------------------------------------------------------------------
# Fundamental / hypothesis / quality checks
# ---------------------------------------------------------------------------


def _evaluate_fundamentals(
    rule: Dict[str, Any],
    ctx: Dict[str, Any],
    as_of: date,
) -> Dict[str, Any]:
    trig = rule.get("triggers", {})
    fund = trig.get("fundamental_triggers") or {}
    window = int(fund.get("announcement_window_days", 30) or 0)
    catalyst_kw = [str(k).lower() for k in fund.get("catalyst_keywords", [])]
    risk_kw = [str(k).lower() for k in fund.get("risk_keywords", [])]
    negation_kw = [str(k).lower() for k in fund.get("negation_keywords", [])]

    items, err = _disclosure_items(ctx["slots"].get("disclosure"))
    # US/HK fallback: when A-share cninfo disclosure is explicitly not_applicable,
    # inspect SEC EDGAR `funda.filings` if available instead of marking UNKNOWN.
    disc_slot = ctx["slots"].get("disclosure")
    if err is not None and isinstance(disc_slot, dict) and disc_slot.get("not_applicable"):
        funda_slot = ctx["slots"].get("funda")
        if isinstance(funda_slot, dict) and isinstance(funda_slot.get("filings"), list):
            items = [
                {
                    "date": f.get("filed_date") or f.get("period_of_report"),
                    "title": f"{f.get('type', '')} {f.get('primary_doc', '')}".strip(),
                    "type": f.get("type", ""),
                    "url": f.get("url", ""),
                }
                for f in funda_slot["filings"]
                if isinstance(f, dict)
            ]
            err = None
        else:
            return {
                "state": "NOT_TRIGGERED",
                "window_days": window,
                "hits": [],
                "catalyst_hits": [],
                "risk_hits": [],
                "negation_hits": [],
                "auto_confirms_fundamentals": False,
                "reason": "非 A 股标的无 cninfo 公告槽位（SEC 8-K/10-Q 请配合 bundle --profile earnings/deep 或 fin-funda 复核）",
            }
    if err is not None:
        return {
            "state": "UNKNOWN",
            "window_days": window,
            "hits": [],
            "catalyst_hits": [],
            "risk_hits": [],
            "negation_hits": [],
            "auto_confirms_fundamentals": False,
            "reason": err,
        }

    cutoff = as_of - timedelta(days=window) if window > 0 else None
    scoped: List[Dict[str, Any]] = []
    for it in items or []:
        title = str(it.get("title") or it.get("name") or "")
        if not title:
            continue
        item_date = _parse_date(it.get("date") or it.get("ann_date") or it.get("time"))
        if cutoff is not None and item_date is not None and item_date < cutoff:
            continue
        scoped.append(it)

    catalyst_hits: List[Dict[str, Any]] = []
    risk_hits: List[Dict[str, Any]] = []
    negation_hits: List[Dict[str, Any]] = []
    for it in scoped:
        title = str(it.get("title") or it.get("name") or "")
        tl = title.lower()
        c_hit = [k for k in catalyst_kw if k and k in tl]
        r_hit = [k for k in risk_kw if k and k in tl]
        n_hit = [k for k in negation_kw if k and k in tl]
        entry = {
            "date": _date_str(it.get("date") or it.get("ann_date") or it.get("time")),
            "title": title,
            "matched_keywords": c_hit or r_hit or n_hit,
            "negation_keywords": n_hit,
            "negated": bool(n_hit),
        }
        if c_hit:
            catalyst_hits.append(entry)
        if r_hit:
            risk_hits.append({**entry, "matched_keywords": r_hit})
        if n_hit:
            negation_hits.append({**entry, "matched_keywords": n_hit})

    all_hits = catalyst_hits + risk_hits + negation_hits
    # Deduplicate by date+title for display.
    seen = set()
    dedup_hits = []
    for h in all_hits:
        key = (h.get("date"), h.get("title"))
        if key in seen:
            continue
        seen.add(key)
        dedup_hits.append(h)

    if dedup_hits:
        notes = ["公告标题命中关键词，需核查公告正文后再判断（不自动确认订单/基本面）"]
        if negation_hits:
            notes.append("含澄清/否认类措辞，尤其不得当作订单或基本面确认")
        return {
            "state": "PENDING_VERIFY",
            "window_days": window,
            "hits": dedup_hits,
            "catalyst_hits": catalyst_hits,
            "risk_hits": risk_hits,
            "negation_hits": negation_hits,
            "auto_confirms_fundamentals": False,
            "reason": "；".join(notes),
        }
    return {
        "state": "NOT_TRIGGERED",
        "window_days": window,
        "hits": [],
        "catalyst_hits": [],
        "risk_hits": [],
        "negation_hits": [],
        "auto_confirms_fundamentals": False,
        "reason": "窗口内公告无命中",
    }


def _evaluate_hypotheses(rule: Dict[str, Any], as_of: date) -> Tuple[List[Dict[str, Any]], List[str]]:
    evaluated: List[Dict[str, Any]] = []
    concerns: List[str] = []
    for hyp in rule.get("hypotheses", []) or []:
        h = copy.deepcopy(hyp)
        hid = str(h.get("id") or "?")
        status = str(h.get("status") or "active").strip().lower()
        due = _parse_date(h.get("next_review_date"))
        overdue = bool(status == "active" and due is not None and due < as_of)
        days_overdue = (as_of - due).days if overdue and due is not None else 0
        challenged = status in ("challenged", "falsified", "pending_verification")
        reason = ""
        if overdue:
            h["state"] = "overdue"
            reason = (
                f"假设 {hid} 复核逾期 {days_overdue} 天"
                f"（next_review_date={due.isoformat()} < as_of={as_of.isoformat()}）"
            )
            concerns.append(reason)
        elif challenged:
            h["state"] = "challenged"
            reason = f"假设 {hid} 状态为 {status}，需要重新评估"
            concerns.append(reason)
        else:
            h["state"] = status
        h["status"] = status
        h["next_review_date"] = due.isoformat() if due else _norm_date_field(h.get("next_review_date"))
        h["overdue"] = overdue
        h["days_overdue"] = days_overdue
        h["challenged"] = challenged
        h["reason"] = reason
        evaluated.append(h)
    return evaluated, concerns


def _evaluate_quality_checks(
    rule: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str]]:
    quality = (rule.get("triggers") or {}).get("quality_checks") or {}
    critical = list(quality.get("critical_slots") or [])
    slots = ctx["slots"]
    meta = ctx["slot_meta"]

    def slot_status(slot: str) -> Tuple[str, str]:
        meta_status = _slot_meta_status(meta, slot)
        raw = slots.get(slot)
        if slot == "quote":
            ok = ctx["price"] is not None and meta_status not in ("missing", "failed")
            return ("OK", "") if ok else ("UNKNOWN", "quote 现价缺失或拉取失败")
        if slot == "history":
            ok = bool(ctx["closes"]) and meta_status not in ("missing", "failed")
            return ("OK", "") if ok else ("UNKNOWN", "history 收盘序列缺失")
        if slot == "trend":
            has_ma = any(ctx["ma"].get(k) is not None for k in ("ma5", "ma20", "ma60"))
            ok = bool(ctx["trend"]) and has_ma and meta_status not in ("missing", "failed")
            return ("OK", "") if ok else ("UNKNOWN", "trend 技术指标缺失")
        if slot == "chip":
            if ctx["chip_source"] == "live":
                return "OK", ""
            if ctx["chip_source"] == "cache":
                return "OK_CACHE", f"实时筹码失败，使用缓存@{ctx['chip_stale_date']}"
            return "UNKNOWN", "chip 实时与缓存均缺失，筹码底=UNKNOWN"
        if slot == "disclosure":
            _, err = _disclosure_items(raw)
            return ("OK", "") if err is None else ("UNKNOWN", err)
        if not isinstance(raw, dict) or not raw:
            return "UNKNOWN", f"{slot} 数据缺失"
        if raw.get("error") or meta_status in ("missing", "failed", "not_applicable"):
            return "UNKNOWN", f"{slot} 拉取失败或不可用"
        if meta_status == "stale":
            return "OK_CACHE", f"{slot} 数据可能过期"
        return "OK", ""

    slot_results: Dict[str, Dict[str, Any]] = {}
    unknown_slots: List[str] = []
    for slot in critical:
        st, reason = slot_status(slot)
        slot_results[slot] = {"status": st, "reason": reason or None}
        if st == "UNKNOWN":
            unknown_slots.append(slot)
    degraded_slots = [s for s in critical if slot_results[s]["status"] == "UNKNOWN"]
    out = {
        "status": "DEGRADED" if unknown_slots else "OK",
        "critical_slots": critical,
        "slots": slot_results,
        "degraded_slots": degraded_slots,
        "sufficiency": ctx["norm"].get("sufficiency"),
    }
    return out, unknown_slots


# ---------------------------------------------------------------------------
# Public pure evaluator
# ---------------------------------------------------------------------------


def evaluate_watch_rules(
    rule_doc: Dict[str, Any],
    bundle_result: Any,
    *,
    as_of_date: Any = None,
    chip_cache: Any = None,
) -> Dict[str, Any]:
    """Evaluate a watch rule against a bundle result. Pure — no network/IO."""
    rule = validate_rule_doc(rule_doc)
    ctx = _build_context(rule, bundle_result, chip_cache=chip_cache)
    as_of = _resolve_as_of_date(as_of_date)
    if as_of_date is None and ctx["norm"].get("as_of"):
        parsed = _parse_date(ctx["norm"].get("as_of"))
        if parsed is not None:
            as_of = parsed

    triggers_cfg = rule.get("triggers", {})
    price_trigger_rows = [
        _evaluate_trigger(t, ctx) for t in triggers_cfg.get("price_triggers", [])
    ]
    invalidation_row = _evaluate_trigger(
        triggers_cfg.get("invalidation") or {"id": "INV", "type": "unknown"}, ctx,
    )
    fundamental = _evaluate_fundamentals(rule, ctx, as_of)
    hypotheses, hyp_concerns = _evaluate_hypotheses(rule, as_of)
    quality, unknown_slots = _evaluate_quality_checks(rule, ctx)

    all_price_rows = price_trigger_rows + [invalidation_row]
    by_id = {row["id"]: row for row in all_price_rows}
    unknown_triggers = [row["id"] for row in all_price_rows if row["state"] == "UNKNOWN"]
    triggered_price = [row for row in price_trigger_rows if row["state"] == "TRIGGERED"]
    invalidation_triggered = invalidation_row["state"] == "TRIGGERED"
    fundamental_verify = fundamental["state"] == "PENDING_VERIFY"
    fundamental_unknown = fundamental["state"] == "UNKNOWN"
    overdue_hyps = [h["id"] for h in hypotheses if h.get("overdue")]
    challenged_hyps = [h["id"] for h in hypotheses if h.get("challenged")]

    review_reasons: List[str] = []
    for row in all_price_rows:
        if row["state"] == "TRIGGERED":
            kind = "invalidation" if row["id"] == invalidation_row["id"] else "trigger"
            review_reasons.append(
                f"{kind} {row['id']} TRIGGERED: {row['label']}"
                + (f"（{row['current']}）" if row.get("current") else "")
            )
        elif row["state"] == "UNKNOWN":
            review_reasons.append(
                f"trigger {row['id']} UNKNOWN: {row.get('reason') or '关键数据缺失'}"
            )
    if fundamental_verify:
        titles = "; ".join(str(h.get("title", ""))[:40] for h in fundamental["hits"][:3])
        review_reasons.append(
            f"fundamental PENDING_VERIFY: 公告命中待核查（{titles}）"
        )
    elif fundamental_unknown:
        review_reasons.append(
            f"fundamental UNKNOWN: {fundamental.get('reason') or '公告数据缺失'}"
        )
    review_reasons.extend(hyp_concerns)
    for slot in unknown_slots:
        entry = quality["slots"].get(slot, {})
        review_reasons.append(
            f"critical data degraded: {slot} UNKNOWN"
            + (f"（{entry.get('reason')}）" if entry.get("reason") else "")
        )

    degraded = bool(unknown_triggers or fundamental_unknown or unknown_slots)
    needs_agent_review = bool(review_reasons)

    if invalidation_triggered:
        action = (
            f"失效：{invalidation_row['label']} 触发 → 不买/不加，按红线离场"
        )
    elif triggered_price:
        first = triggered_price[0]
        action = f"触发 {first['id']} {first['label']} → 按规则执行并复核"
    elif fundamental_verify:
        action = "公告命中待核查（PENDING_VERIFY）→ 先核查公告正文，不自动确认基本面"
    elif hyp_concerns:
        action = "假设复核逾期/受挑战 → 更新假设与论文基线"
    elif degraded:
        action = (
            "数据降级：" + ",".join(
                [*unknown_triggers, *([s for s in unknown_slots])]
            ) + " 为 UNKNOWN → 补数据后重跑"
        )
    else:
        action = "无触发 → 静默（无需 agent 复核）"

    return {
        "code": rule["code"],
        "name": rule["name"],
        "rule_version": rule.get("rule_version"),
        "as_of_date": as_of.isoformat(),
        "thesis_baseline": copy.deepcopy(rule.get("thesis_baseline")),
        "price_triggers": price_trigger_rows,
        "invalidation": invalidation_row,
        "triggers": {
            **{row["id"]: row for row in price_trigger_rows},
            invalidation_row["id"]: invalidation_row,
            "fundamental": fundamental,
        },
        "fundamental_triggers": fundamental,
        "hypotheses": hypotheses,
        "overdue_hypotheses": overdue_hyps,
        "challenged_hypotheses": challenged_hyps,
        "quality_checks": quality,
        "trigger_states": {row["id"]: row["state"] for row in all_price_rows},
        "unknown_triggers": unknown_triggers,
        "degraded": degraded,
        "needs_agent_review": needs_agent_review,
        "review_reasons": review_reasons,
        "action": action,
        "chip": {
            "source": ctx["chip_source"],
            "stale_date": ctx["chip_stale_date"],
            "floor": ctx["floor"],
        },
        "levels": {
            "price": ctx["price"],
            "floor": ctx["floor"],
            "ma5": ctx["ma"].get("ma5"),
            "ma20": ctx["ma"].get("ma20"),
            "ma60": ctx["ma"].get("ma60"),
            "avg_cost": ctx["ma"].get("avg_cost"),
            "reversal": by_id.get("T3", {}).get("current"),
        },
        "data_gaps": {
            "unknown_triggers": unknown_triggers,
            "unknown_slots": unknown_slots,
            "fundamental_state": fundamental["state"],
        },
    }
