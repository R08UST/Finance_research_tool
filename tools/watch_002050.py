"""Quantified buy-trigger watchlist for 三花智控 (002050).

Pulls live data via the project's own ai_cli subcommands and evaluates a fixed
set of buy/abort triggers as PASS / PENDING / PENDING_VERIFY / TRIGGERED /
UNKNOWN, then prints a one-screen 盯盘清单 with current values vs thresholds
and a single "今日动作" verdict.

Thesis (as of 2026-06-02): good company, expensive price, bad timing. The
de-rating is 杀估值+杀情绪, not 杀业绩. So we do NOT bottom-fish; we wait for one
of the quantified right-side signals below.

Levels are re-read live each run (MA60 / MA20 / chip floors move), so the
thresholds below auto-update — only the *rules* are hard-coded.

Usage:
    .venv/bin/python tools/watch_002050.py
    .venv/bin/python tools/watch_002050.py --code 002050   # reusable for others
    .venv/bin/python tools/watch_002050.py --json          # machine-readable
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = str(ROOT / ".venv" / "bin" / "python")

# ----- fixed rule parameters (the strategy; everything else is read live) -----
FLOOR_BUFFER = 0.0          # use the 90% chip low as the floor directly
RECLAIM_CONSEC = 2          # closes required above MA60 to confirm reclaim
VOLUME_CONFIRM = 1.0        # volume_ratio_5d threshold for "放量"
BREAKDOWN_VOL = 1.5         # volume_ratio_5d above this on a floor break = real breakdown
CATALYST_KW = ("定点", "订单", "中标", "Optimus", "机器人", "执行器", "量产")
REDUCTION_KW = ("减持",)
# Words that make a keyword hit even more clearly a "verify the full text" case
# (澄清/否认公告 must never be treated as a confirmed fundamental catalyst).
NEGATION_KW = ("澄清", "否认", "不实", "不存在", "未签署", "无重大", "风险提示")

_STATUS_DISPLAY = {
    "PASS": "✅ PASS",
    "PENDING": "⬜ PENDING",
    "PENDING_VERIFY": "⚠ PENDING_VERIFY",
    "TRIGGERED": "🔴 TRIGGERED",
    "NOT_TRIGGERED": "🟢 ok",
    "UNKNOWN": "❓ UNKNOWN",
}


def _status(state: str) -> str:
    return _STATUS_DISPLAY.get(state, state)


def _run(args: list[str]) -> dict:
    """Run an ai_cli subcommand and return parsed JSON (or {} on failure)."""
    try:
        out = subprocess.run(
            [PY, "-m", "ai_cli", *args],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        ).stdout.strip()
        return json.loads(out) if out else {}
    except Exception as exc:  # noqa: BLE001
        return {"_error": str(exc)}


def _chip_cache_path(code: str) -> Path:
    d = ROOT / "data"
    d.mkdir(exist_ok=True)
    return d / f"chip_cache_{code}.json"


def _load_chip_cache(code: str) -> dict:
    p = _chip_cache_path(code)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_chip_cache(code: str, chip: dict) -> None:
    try:
        _chip_cache_path(code).write_text(
            json.dumps(chip, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:  # noqa: BLE001
        pass


def _g(d: dict, *path, default=None):
    cur = d
    for k in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


def _num(v) -> bool:
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
    )


def _fmt(v, nd=2):
    return f"{v:.{nd}f}" if _num(v) else "—"


def _dw(s: str) -> int:
    """Display width counting CJK/wide chars as 2."""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in str(s))


def _pad(s: str, width: int) -> str:
    s = str(s)
    return s + " " * max(0, width - _dw(s))


def _first_bundle(stock: dict) -> dict:
    if not isinstance(stock, dict):
        return {}
    results = stock.get("results")
    if isinstance(results, list) and results and isinstance(results[0], dict):
        return results[0]
    # Tolerate being passed a bare stock bundle (quote / trend / chip ...).
    if any(k in stock for k in ("quote", "trend", "chip", "history")):
        return stock
    return {}


def _disclosure_failed(disc: dict) -> bool:
    """True when the disclosure fetch failed (distinct from 'zero items')."""
    if not isinstance(disc, dict) or not disc:
        return True
    if disc.get("_error"):
        return True
    if not disc.get("ok"):
        return True
    result = disc.get("result")
    if not isinstance(result, dict):
        return True
    if result.get("error"):
        return True
    return False


def _extract_closes(history: dict):
    """Return ordered [(date, close)] from the ``history`` slot, or None."""
    if not isinstance(history, dict) or history.get("error"):
        return None
    data = history.get("data")
    if not isinstance(data, list) or not data:
        return None
    rows = []
    for item in data:
        if not isinstance(item, dict):
            continue
        c = item.get("close")
        if _num(c):
            rows.append((str(item.get("date") or ""), float(c)))
    if not rows:
        return None
    if all(d for d, _ in rows):
        rows.sort(key=lambda x: x[0])
        dedup = []
        for d, c in rows:
            if dedup and dedup[-1][0] == d:
                dedup[-1] = (d, c)
            else:
                dedup.append((d, c))
        rows = dedup
    return rows or None


def _evaluate_t2(history: dict, vr5):
    """Require the last RECLAIM_CONSEC completed closes above their own MA60.

    Each day's MA60 is computed from the trailing 60 closes ending on that day
    (so we need at least 60 + 1 = 61 closes to check two consecutive days).
    Returns (state, current_text, reason, closes_info).
    """
    rows = _extract_closes(history)
    min_needed = 60 + RECLAIM_CONSEC - 1  # 61
    if not rows or len(rows) < min_needed:
        have = len(rows) if rows else 0
        reason = f"历史收盘序列不足({have}<{min_needed}),无法确认连续{RECLAIM_CONSEC}日收盘站上MA60"
        return "UNKNOWN", f"历史不足({have}日) {reason}", reason, None

    closes = [c for _, c in rows]
    n = len(closes)
    prev_close, last_close = closes[-2], closes[-1]
    ma_prev = sum(closes[n - 61:n - 1]) / 60.0
    ma_last = sum(closes[n - 60:n]) / 60.0
    above_prev = prev_close > ma_prev
    above_last = last_close > ma_last
    both_above = above_prev and above_last
    vol_ok = _num(vr5) and vr5 >= VOLUME_CONFIRM

    prev_date, last_date = rows[-2][0], rows[-1][0]
    cur = (
        f"收 {_fmt(prev_close)}/{_fmt(last_close)} vs MA60 "
        f"{_fmt(ma_prev)}/{_fmt(ma_last)} | 量比5d {_fmt(vr5, 2)}"
    )
    reason = None
    if both_above and vol_ok:
        state = "PASS"
    elif both_above and not vol_ok:
        if not _num(vr5):
            state = "UNKNOWN"
            reason = "连续2日收盘站上MA60,但量比5d缺失,无法确认放量"
        else:
            state = "PENDING"
            reason = f"连续2日站上MA60但量比5d {vr5:.2f} < {VOLUME_CONFIRM}"
    elif above_last:
        state = "PENDING"
        reason = f"仅最近1日({last_date})收盘站上MA60,前一日({prev_date})未站上"
    else:
        state = "PENDING"
        reason = f"最近收盘({last_date})仍在MA60下方"

    info = {
        "closes": [
            {"date": prev_date, "close": prev_close, "ma60": ma_prev, "above": above_prev},
            {"date": last_date, "close": last_close, "ma60": ma_last, "above": above_last},
        ],
        "volume_ratio_5d": vr5 if _num(vr5) else None,
        "vol_ok": vol_ok,
        "reason": reason,
    }
    return state, cur, reason, info


def evaluate_watch(stock: dict, sent: dict, disc: dict, chip_cache: dict | None = None) -> dict:
    """Pure evaluation of the watch rules. No network, no file I/O, no printing."""
    r = _first_bundle(stock)
    q = r.get("quote") if isinstance(r.get("quote"), dict) else {}
    t = r.get("trend") if isinstance(r.get("trend"), dict) else {}
    ch = r.get("chip") if isinstance(r.get("chip"), dict) else {}
    history = r.get("history") if isinstance(r.get("history"), dict) else {}

    # Chip slot is flaky (eastmoney resets/throttle). On a good pull, use it;
    # otherwise fall back to the last-good cache. NEVER use a hard-coded floor.
    chip_source = "missing"
    chip_stale_date = None
    if _num(ch.get("cost_90_low")):
        chip_source = "live"
    else:
        cached = chip_cache if isinstance(chip_cache, dict) else {}
        if _num(cached.get("cost_90_low")):
            ch = cached
            chip_source = "cache"
            chip_stale_date = cached.get("date")
        else:
            ch = {}

    price = _g(q, "price")
    pre_close = _g(q, "pre_close")
    open_ = _g(q, "open")
    low = _g(q, "low")
    pe = _g(q, "pe_ratio")
    change_pct = _g(q, "change_pct")
    ma5, ma20, ma60 = _g(t, "ma5"), _g(t, "ma20"), _g(t, "ma60")
    vr5 = _g(t, "volume_ratio_5d")
    rsi6 = _g(t, "rsi_6")
    trend_status = _g(t, "trend_status")
    score = _g(t, "signal_score")
    chip_floor = _g(ch, "cost_90_low") if _num(_g(ch, "cost_90_low")) else None
    chip_70low = _g(ch, "cost_70_low")
    avg_cost = _g(ch, "avg_cost")
    profit_ratio = _g(ch, "profit_ratio")

    floor = chip_floor if _num(chip_floor) else None
    reclaim = round(ma60, 2) if _num(ma60) else None
    reversal_walls = [x for x in [ma20, avg_cost] if _num(x)]
    reversal = max(reversal_walls) if reversal_walls else None

    # ----- disclosure -----
    disc_failed = _disclosure_failed(disc)
    items = [] if disc_failed else (_g(disc, "result", "items", default=[]) or [])
    if not isinstance(items, list):
        items = []
    recent_reduction = [
        it for it in items
        if isinstance(it, dict) and any(k in str(it.get("title", "")) for k in REDUCTION_KW)
    ]
    recent_catalyst = [
        it for it in items
        if isinstance(it, dict) and any(k in str(it.get("title", "")) for k in CATALYST_KW)
    ]
    negated_hits = [
        it for it in recent_catalyst
        if any(k in str(it.get("title", "")) for k in NEGATION_KW)
    ]

    if disc_failed:
        reduction_line = " ⚠ 近30日减持类公告: UNKNOWN / 拉取失败"
    elif recent_reduction:
        first = recent_reduction[0]
        reduction_line = (
            f" ⚠ 近30日减持类公告: {len(recent_reduction)} 条 "
            f"(最近: {first.get('date')} {str(first.get('title',''))[:24]})"
        )
    else:
        reduction_line = " ✓ 近30日无新增减持类公告"

    # ----- sentiment -----
    hot = _g(sent, "result", "signals", "em_hot_rank", "rank")
    xq = _g(sent, "result", "signals", "xueqiu_followers", "followers")

    rows = []

    def add_row(tid, label, threshold, current, state, reason=None):
        rows.append({
            "id": tid,
            "label": label,
            "threshold": threshold,
            "current": current,
            "state": state,
            "status": _status(state),
            "reason": reason,
        })

    # T1 试错档: pulled to floor zone AND holding AND 止跌
    if floor is None or not _num(price):
        t1_state = "UNKNOWN"
        t1_cur = f"价{_fmt(price)} 低{_fmt(low)} | 筹码底缺失(floor=None)"
        t1_reason = "筹码底数据缺失，不能判断是否进入筹码底企稳区"
    elif not _num(low) or not (_num(open_) or _num(rsi6)):
        t1_state = "UNKNOWN"
        t1_cur = f"价{_fmt(price)} 低{_fmt(low)} 阳={price >= open_ if _num(open_) else '—'} RSI6={_fmt(rsi6, 1)}"
        t1_reason = "当日低点 / 开盘价 / RSI6 缺失，无法判断是否止跌"
    else:
        near_floor = price <= floor * 1.015
        holds = low >= floor * 0.99
        is_yang = _num(open_) and price >= open_
        stop_falling = bool(is_yang or (_num(rsi6) and rsi6 < 20))
        t1_state = "PASS" if (near_floor and holds and stop_falling) else "PENDING"
        t1_cur = (
            f"价{_fmt(price)} 低{_fmt(low)} "
            f"阳={price >= open_ if _num(open_) else '—'} RSI6={_fmt(rsi6, 1)}"
        )
        t1_reason = None
    add_row(
        "T1", "T1 试错档(小仓·信仰者)",
        f"价≤{_fmt(floor * 1.015 if floor is not None else None)} 且 收阳/超卖 且 守{_fmt(floor)}",
        t1_cur, t1_state, t1_reason,
    )

    # T2 确认档: last two completed closes above MA60 + volume confirm
    t2_state, t2_cur, t2_reason, t2_info = _evaluate_t2(history, vr5)
    if reclaim is None and t2_info:
        last_bar = t2_info["closes"][-1]
        reclaim = round(last_bar["ma60"], 2)
    add_row(
        "T2", "T2 确认档(加到2/3)·收复MA60",
        f"收盘>{_fmt(reclaim)}(连续{RECLAIM_CONSEC}日) 且 量比5d≥{VOLUME_CONFIRM}",
        t2_cur, t2_state, t2_reason,
    )

    # T3 反转档: break MA20 / cost wall
    if reversal is None or not _num(price):
        t3_state = "UNKNOWN"
        t3_cur = f"价{_fmt(price)} vs 墙 {_fmt(reversal)}"
        t3_reason = "MA20 与筹码成本线均缺失，无法确认反转墙"
    elif not _num(vr5):
        t3_state = "UNKNOWN"
        t3_cur = f"价{_fmt(price)} vs 墙 {_fmt(reversal)} | 量比5d缺失"
        t3_reason = "量比5d缺失，无法确认放量突破"
    else:
        t3_state = "PASS" if (price > reversal and vr5 >= VOLUME_CONFIRM) else "PENDING"
        t3_cur = f"价{_fmt(price)} vs 墙 {_fmt(reversal)}"
        t3_reason = None
    add_row(
        "T3", "T3 反转档(补齐)·破MA20/成本墙",
        f"收盘>{_fmt(reversal)} 且 放量",
        t3_cur, t3_state, t3_reason,
    )

    # T4 基本面开关: title keyword hit is ONLY a PENDING_VERIFY event, never an
    # automatic PASS / buy signal.
    if disc_failed:
        t4_state = "UNKNOWN"
        t4_cur = "UNKNOWN / 拉取失败"
        t4_reason = "公告拉取失败，无法判断基本面催化"
    elif recent_catalyst:
        first = recent_catalyst[0]
        t4_state = "PENDING_VERIFY"
        t4_cur = str(first.get("title", ""))[:30]
        note = "公告标题命中关键词，需核查公告正文后再判断是否构成基本面催化(不自动买入)"
        if negated_hits:
            note += "；含澄清/否认类措辞，尤其警惕误触发"
        t4_reason = note
    else:
        t4_state = "PENDING"
        t4_cur = "无"
        t4_reason = None
    add_row(
        "T4", "T4 基本面开关(可越过技术)·定点/订单/量产",
        "近30日公告含 定点/订单/量产/Optimus 等",
        t4_cur, t4_state, t4_reason,
    )

    # INV 失效: break floor on volume
    if floor is None or not _num(price):
        inv_state = "UNKNOWN"
        inv_reason = "筹码底 / 现价缺失，无法判断是否放量破底"
    elif price >= floor:
        inv_state = "NOT_TRIGGERED"
        inv_reason = None
    elif not _num(vr5):
        inv_state = "UNKNOWN"
        inv_reason = "收盘已跌破筹码底，但量比5d缺失，无法确认是否放量"
    elif vr5 > BREAKDOWN_VOL:
        inv_state = "TRIGGERED"
        inv_reason = None
    else:
        inv_state = "NOT_TRIGGERED"
        inv_reason = None
    add_row(
        "INV", "⛔ INV 失效(不加/不补)·放量破筹码底",
        f"收盘<{_fmt(floor)} 且 量比5d>{BREAKDOWN_VOL}",
        f"价{_fmt(price)} | 量比5d {_fmt(vr5, 2)}",
        inv_state, inv_reason,
    )

    by_id = {row["id"]: row for row in rows}
    t1, t2, t3, t4, inv = (
        by_id["T1"]["state"], by_id["T2"]["state"], by_id["T3"]["state"],
        by_id["T4"]["state"], by_id["INV"]["state"],
    )

    # ----- data gaps / degraded state -----
    gaps = []
    if not _num(price):
        gaps.append("quote(现价缺失)")
    if chip_source == "cache":
        gaps.append(f"chip(实时失败,用缓存@{chip_stale_date})")
    elif chip_source == "missing":
        gaps.append("chip(无实时无缓存,筹码底=UNKNOWN)")
    if t2 == "UNKNOWN":
        gaps.append(f"history({t2_reason})")
    if disc_failed:
        gaps.append("disclosure(拉取失败,减持与T4=UNKNOWN)")
    if isinstance(_g(sent, "result", "signals", "baidu_vote", "error"), str):
        gaps.append("baidu_vote")

    unknowns = [row["id"] for row in rows if row["state"] == "UNKNOWN"]
    degraded = bool(unknowns)

    # ----- verdict -----
    if inv == "TRIGGERED":
        base = "失效:放量跌破筹码底 → 不买/不加,等更低或等T4基本面催化"
    elif t3 == "PASS":
        base = "T3 趋势反转 → 补齐仓位"
    elif t2 == "PASS":
        base = "T2 收复MA60+放量 → 加仓至2/3(更稳的右侧起点)"
    elif t1 == "PASS":
        base = "T1 筹码底企稳 → 小仓试错(1/3),止损" + _fmt(
            (floor * 0.99 - 0.01) if floor is not None else None
        )
    elif t4 == "PENDING_VERIFY":
        base = "T4 公告命中关键词 PENDING_VERIFY(待核查) → 先核查公告正文,不自动买入;当前无技术触发"
    elif degraded:
        base = (
            f"⚠ 数据降级: {','.join(unknowns)} 为 UNKNOWN "
            "→ 无法给出正常'无触发'结论,补数据后重跑"
        )
    else:
        base = "无触发 → 空仓等待。现处悬空区(上有套牢墙/下有未确认支撑),不接刀"

    notes = []
    if base.startswith("T4 公告") is False and t4 == "PENDING_VERIFY":
        notes.append("另有T4公告待核查(PENDING_VERIFY)")
    if degraded and not base.startswith("⚠ 数据降级"):
        notes.append(f"⚠ 数据降级: UNKNOWN={','.join(unknowns)}")
    action = base + ("｜" + "；".join(notes) if notes else "")

    name = _g(q, "name", default=None)
    code = r.get("code")
    if not code and isinstance(stock, dict):
        results = stock.get("results")
        if isinstance(results, list) and results and isinstance(results[0], dict):
            code = results[0].get("code")
    return {
        "code": code,
        "name": name,
        "as_of": _g(stock, "as_of", default=_g(sent, "as_of", default="?")),
        "price": price,
        "change_pct": change_pct,
        "pe": pe,
        "trend_status": trend_status,
        "signal_score": score,
        "chip": {
            "source": chip_source,
            "stale_date": chip_stale_date,
            "floor": floor,
            "cost_70_low": chip_70low,
            "avg_cost": avg_cost,
            "profit_ratio": profit_ratio,
        },
        "floor": floor,
        "reclaim": reclaim,
        "reversal": reversal,
        "levels": {
            "floor": floor,
            "ma5": ma5,
            "ma20": ma20,
            "ma60": reclaim,
            "reversal": reversal,
        },
        "sentiment": {"em_hot_rank": hot, "xueqiu_followers": xq},
        "t2_detail": t2_info,
        "disclosure": {
            "status": "failed" if disc_failed else "ok",
            "reduction_count": len(recent_reduction),
            "reduction_items": recent_reduction,
            "catalyst_items": recent_catalyst,
            "negated_hits": negated_hits,
            "reduction_line": reduction_line,
        },
        "rows": rows,
        "triggers": {row["id"]: {k: row[k] for k in ("state", "status", "threshold", "current", "reason")} for row in rows},
        "statuses": {row["id"]: row["state"] for row in rows},
        "unknown_triggers": unknowns,
        "degraded": degraded,
        "gaps": gaps,
        "action": action,
    }


def render_report(ev: dict) -> str:
    lines = []
    code = ev.get("code") or "002050"
    name = ev.get("name") or code
    price = ev.get("price")
    change_pct = ev.get("change_pct")
    chip = ev.get("chip", {})
    levels = ev.get("levels", {})
    sent = ev.get("sentiment", {})

    lines.append("")
    lines.append("=" * 78)
    lines.append(f" 盯盘清单 · {name}({code}) · as_of {ev.get('as_of', '?')}")
    lines.append("=" * 78)
    chg = f"{'+' if _num(change_pct) and change_pct >= 0 else ''}{_fmt(change_pct)}%"
    lines.append(
        f" 现价 {_fmt(price)}  ({chg})"
        f"  PE {_fmt(ev.get('pe'), 1)}  趋势 {ev.get('trend_status')}"
        f"  signal_score {ev.get('signal_score')}"
    )
    if chip.get("source") == "cache":
        chip_tag = f" (筹码=缓存@{chip.get('stale_date')})"
    elif chip.get("source") == "missing":
        chip_tag = " (筹码缺失!)"
    else:
        chip_tag = ""
    lines.append(
        f" 关键位: 筹码底(90%low) {_fmt(levels.get('floor'))} | 70%low {_fmt(chip.get('cost_70_low'))} | "
        f"MA60 {_fmt(levels.get('ma60'))} | MA20 {_fmt(levels.get('ma20'))} | "
        f"成本线 {_fmt(chip.get('avg_cost'))}{chip_tag}"
    )
    pr = chip.get("profit_ratio")
    pr_txt = f"{pr * 100:.1f}%" if _num(pr) else "—"
    lines.append(
        f" 筹码盈利比 {pr_txt}  | 东财人气榜 #{sent.get('em_hot_rank')}  | "
        f"雪球关注 {sent.get('xueqiu_followers')}"
    )
    lines.append(ev.get("disclosure", {}).get("reduction_line", ""))
    if ev.get("degraded"):
        lines.append(f" ⚠ 数据降级: UNKNOWN={','.join(ev.get('unknown_triggers', []))}")
    lines.append("-" * 78)
    lines.append(f" {_pad('触发条件', 34)}{_pad('阈值', 30)}{_pad('当前', 30)}状态")
    lines.append("-" * 78)
    for row in ev.get("rows", []):
        lines.append(
            f" {_pad(row['label'], 34)}{_pad(row['threshold'], 30)}"
            f"{_pad(row['current'], 30)}{row['status']}"
        )
    lines.append("-" * 78)
    lines.append(f" 👉 今日动作: {ev.get('action')}")
    lines.append("=" * 78)
    gaps = ev.get("gaps") or []
    if gaps:
        lines.append(f" [数据缺口: {', '.join(gaps)} — 受影响行已降级为 UNKNOWN]\n")
    else:
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="002050")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--json", action="store_true",
                    help="输出机器可读评估结果（单行 JSON）")
    args = ap.parse_args()
    code = args.code

    # Need >=61 closes to compute MA60 for each of the last two completed days.
    days = max(args.days, 70)
    stock = _run(["stock-data", "--codes", code, "--days", str(days), "--no-news"])
    sent = _run(["sentiment-data", "--code", code])
    disc = _run(["disclosure-data", "--code", code, "--days", "30", "--limit", "60"])

    bundle = _first_bundle(stock)
    ch = bundle.get("chip") if isinstance(bundle.get("chip"), dict) else {}
    if _num(ch.get("cost_90_low")):
        _save_chip_cache(code, ch)
    chip_cache = _load_chip_cache(code)

    ev = evaluate_watch(stock, sent, disc, chip_cache=chip_cache)
    if not ev.get("code"):
        ev["code"] = code

    if args.json:
        print(json.dumps(ev, ensure_ascii=False, default=str))
    else:
        print(render_report(ev))

    # Exit 2 signals degraded data (core trigger UNKNOWN), distinct from a
    # normal 0 run so cron / callers can notice the report is incomplete.
    return 2 if ev.get("degraded") else 0


if __name__ == "__main__":
    raise SystemExit(main())
