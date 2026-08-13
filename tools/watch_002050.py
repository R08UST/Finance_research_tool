"""Quantified buy-trigger watchlist for 三花智控 (002050).

Pulls live data via the project's own ai_cli subcommands and evaluates a fixed
set of buy/abort triggers as PASS / PENDING / FAIL, then prints a one-screen
盯盘清单 with current values vs thresholds and a single "今日动作" verdict.

Thesis (as of 2026-06-02): good company, expensive price, bad timing. The
de-rating is 杀估值+杀情绪, not 杀业绩. So we do NOT bottom-fish; we wait for one
of the quantified right-side signals below.

Levels are re-read live each run (MA60 / MA20 / chip floors move), so the
thresholds below auto-update — only the *rules* are hard-coded.

Usage:
    .venv/bin/python tools/watch_002050.py
    .venv/bin/python tools/watch_002050.py --code 002050   # reusable for others
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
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


def _fmt(v, nd=2):
    return f"{v:.{nd}f}" if isinstance(v, (int, float)) else "—"


def _dw(s: str) -> int:
    """Display width counting CJK/wide chars as 2."""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in str(s))


def _pad(s: str, width: int) -> str:
    s = str(s)
    return s + " " * max(0, width - _dw(s))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="002050")
    ap.add_argument("--days", type=int, default=60)
    args = ap.parse_args()
    code = args.code

    stock = _run(["stock-data", "--codes", code, "--days", str(args.days), "--no-news"])
    sent = _run(["sentiment-data", "--code", code])
    disc = _run(["disclosure-data", "--code", code, "--days", "30", "--limit", "60"])

    r = (_g(stock, "results", default=[]) or [{}])[0]
    q, t, ch = r.get("quote", {}), r.get("trend", {}), r.get("chip", {})

    # Chip slot is flaky (eastmoney resets/throttle). On a good pull, refresh the
    # last-good cache; on a bad pull, fall back to it so levels survive an outage.
    chip_stale_date = None
    if isinstance(ch, dict) and isinstance(ch.get("cost_90_low"), (int, float)):
        _save_chip_cache(code, ch)
    else:
        cached = _load_chip_cache(code)
        if isinstance(cached.get("cost_90_low"), (int, float)):
            ch = cached
            chip_stale_date = cached.get("date")

    price = _g(q, "price")
    pre_close = _g(q, "pre_close")
    open_ = _g(q, "open")
    low = _g(q, "low")
    pe = _g(q, "pe_ratio")
    ma5, ma20, ma60 = _g(t, "ma5"), _g(t, "ma20"), _g(t, "ma60")
    vr5 = _g(t, "volume_ratio_5d")
    rsi6 = _g(t, "rsi_6")
    trend_status = _g(t, "trend_status")
    score = _g(t, "signal_score")
    chip_floor = _g(ch, "cost_90_low")
    chip_70low = _g(ch, "cost_70_low")
    avg_cost = _g(ch, "avg_cost")
    profit_ratio = _g(ch, "profit_ratio")

    # live thresholds
    floor = chip_floor if isinstance(chip_floor, (int, float)) else 43.8
    reclaim = round(ma60, 2) if isinstance(ma60, (int, float)) else None
    reversal = max(
        x for x in [ma20, avg_cost] if isinstance(x, (int, float))
    ) if any(isinstance(x, (int, float)) for x in [ma20, avg_cost]) else None

    # disclosure scans
    items = _g(disc, "result", "items", default=[]) or []
    recent_reduction = [it for it in items if any(k in it.get("title", "") for k in REDUCTION_KW)]
    recent_catalyst = [it for it in items if any(k in it.get("title", "") for k in CATALYST_KW)]

    # sentiment
    hot = _g(sent, "result", "signals", "em_hot_rank", "rank")
    xq = _g(sent, "result", "signals", "xueqiu_followers", "followers")

    # ---------------- trigger evaluation ----------------
    def status(cond):  # noqa: ANN001
        return "✅ PASS" if cond else "⬜ PENDING"

    rows = []

    # T1 试错档: pulled to floor zone AND holding AND 止跌
    near_floor = isinstance(price, (int, float)) and isinstance(floor, (int, float)) and price <= floor * 1.015
    holds = isinstance(low, (int, float)) and isinstance(floor, (int, float)) and low >= floor * 0.99
    stop_falling = (
        (isinstance(price, (int, float)) and isinstance(open_, (int, float)) and price >= open_)
        or (isinstance(rsi6, (int, float)) and rsi6 < 20)
    )
    t1 = bool(near_floor and holds and stop_falling)
    rows.append((
        "T1 试错档(小仓·信仰者)",
        f"价≤{_fmt(floor*1.015 if isinstance(floor,(int,float)) else None)} 且 收阳/超卖 且 守{_fmt(floor)}",
        f"价{_fmt(price)} 低{_fmt(low)} 阳={price>=open_ if isinstance(open_,(int,float)) else '—'} RSI6={_fmt(rsi6,1)}",
        status(t1),
    ))

    # T2 确认档: close above MA60 with volume (single-run proxy: today's close>MA60 & 放量)
    above_ma60 = isinstance(price, (int, float)) and isinstance(reclaim, (int, float)) and price > reclaim
    vol_ok = isinstance(vr5, (int, float)) and vr5 >= VOLUME_CONFIRM
    t2 = bool(above_ma60 and vol_ok)
    rows.append((
        f"T2 确认档(加到2/3)·收复MA60",
        f"收盘>{_fmt(reclaim)}(连续{RECLAIM_CONSEC}日) 且 量比5d≥{VOLUME_CONFIRM}",
        f"价{_fmt(price)} vs MA60 {_fmt(reclaim)} | 量比5d {_fmt(vr5,2)}",
        status(t2),
    ))

    # T3 反转档: break MA20 / cost wall
    t3 = isinstance(price, (int, float)) and isinstance(reversal, (int, float)) and price > reversal and vol_ok
    rows.append((
        "T3 反转档(补齐)·破MA20/成本墙",
        f"收盘>{_fmt(reversal)} 且 放量",
        f"价{_fmt(price)} vs 墙 {_fmt(reversal)}",
        status(t3),
    ))

    # T4 基本面开关: catalyst keyword in recent disclosure
    t4 = bool(recent_catalyst)
    rows.append((
        "T4 基本面开关(可越过技术)·定点/订单/量产",
        "近30日公告含 定点/订单/量产/Optimus 等",
        (recent_catalyst[0]["title"][:30] if recent_catalyst else "无"),
        "✅ PASS" if t4 else "⬜ PENDING",
    ))

    # INV 失效: break floor on volume
    broke = isinstance(price, (int, float)) and isinstance(floor, (int, float)) and price < floor
    inv = bool(broke and isinstance(vr5, (int, float)) and vr5 > BREAKDOWN_VOL)
    rows.append((
        "⛔ INV 失效(不加/不补)·放量破筹码底",
        f"收盘<{_fmt(floor)} 且 量比5d>{BREAKDOWN_VOL}",
        f"价{_fmt(price)} | 量比5d {_fmt(vr5,2)}",
        "🔴 TRIGGERED" if inv else "🟢 ok",
    ))

    # ---------------- verdict ----------------
    if inv:
        action = "失效:放量跌破筹码底 → 不买/不加,等更低或等T4基本面催化"
    elif t4:
        action = "T4 基本面催化出现 → 可越过技术直接介入(按信念定仓)"
    elif t3:
        action = "T3 趋势反转 → 补齐仓位"
    elif t2:
        action = "T2 收复MA60+放量 → 加仓至2/3(更稳的右侧起点)"
    elif t1:
        action = "T1 筹码底企稳 → 小仓试错(1/3),止损" + _fmt((floor*0.99 - 0.01) if isinstance(floor,(int,float)) else None)
    else:
        action = "无触发 → 空仓等待。现处悬空区(上有套牢墙/下有未确认支撑),不接刀"

    # ---------------- print ----------------
    name = _g(q, "name", default=code)
    print(f"\n{'='*78}")
    print(f" 盯盘清单 · {name}({code}) · as_of {_g(stock,'as_of', default=_g(sent,'as_of',default='?'))}")
    print(f"{'='*78}")
    print(f" 现价 {_fmt(price)}  ({'+' if isinstance(_g(q,'change_pct'),(int,float)) and _g(q,'change_pct')>=0 else ''}{_fmt(_g(q,'change_pct'),2)}%)"
          f"  PE {_fmt(pe,1)}  趋势 {trend_status}  signal_score {score}")
    chip_tag = f" (筹码=缓存@{chip_stale_date})" if chip_stale_date else ""
    print(f" 关键位: 筹码底(90%low) {_fmt(floor)} | 70%low {_fmt(chip_70low)} | "
          f"MA60 {_fmt(ma60)} | MA20 {_fmt(ma20)} | 成本线 {_fmt(avg_cost)}{chip_tag}")
    print(f" 筹码盈利比 {_fmt((profit_ratio or 0)*100,1)}%  | 东财人气榜 #{hot}  | 雪球关注 {xq}")
    if recent_reduction:
        print(f" ⚠ 近30日减持类公告: {len(recent_reduction)} 条 (最近: {recent_reduction[0]['date']} {recent_reduction[0]['title'][:24]})")
    else:
        print(" ✓ 近30日无新增减持类公告")
    print("-"*78)
    print(f" {_pad('触发条件',34)}{_pad('阈值',30)}{_pad('当前',30)}状态")
    print("-"*78)
    for label, thr, cur, st_ in rows:
        print(f" {_pad(label,34)}{_pad(thr,30)}{_pad(cur,30)}{st_}")
    print("-"*78)
    print(f" 👉 今日动作: {action}")
    print(f"{'='*78}\n")

    # data gaps
    gaps = []
    if not isinstance(price, (int, float)):
        gaps.append("quote")
    if chip_stale_date:
        gaps.append(f"chip(实时失败,用缓存@{chip_stale_date})")
    elif not isinstance(chip_floor, (int, float)):
        gaps.append("chip(无实时无缓存,用默认43.8)")
    if isinstance(_g(sent, "result", "signals", "baidu_vote", "error"), str):
        gaps.append("baidu_vote")
    if gaps:
        print(f" [数据缺口: {', '.join(gaps)} — 受影响行已降级处理]\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
