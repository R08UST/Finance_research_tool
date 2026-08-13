#!/usr/bin/env bash
# Daily EOD watch report for 三花智控 (002050).
# Invoked by Windows Task Scheduler at 18:00 (via run_hidden.vbs -> .cmd -> wsl).
# Writes a dated report file under reports/. No popups, no network email.
set -uo pipefail
export TZ='Asia/Shanghai'

REPO="/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool"
cd "$REPO" || exit 1
mkdir -p reports

# --- trading-day guard: 03:00 跑的是"昨天"的收盘,昨日非交易日(周末/节假日)则无新数据,跳过 ---
if ! .venv/bin/python tools/is_trading_day.py 2>>reports/run.log; then
    echo "[$(date '+%F %T')] skip 002050 — 昨日非交易日,无新数据" >> reports/run.log
    exit 0
fi

STAMP="$(date +%Y%m%d)"
OUT="reports/watch_002050_${STAMP}.txt"

{
  echo "================ 三花智控 002050 每日盯盘报告 ================"
  echo "生成时间: $(date '+%Y-%m-%d %H:%M:%S %Z')"
  echo
  .venv/bin/python tools/watch_002050.py 2>/dev/null
} > "$OUT" 2>&1

# keep a stable 'latest' pointer for quick opening
cp -f "$OUT" reports/watch_002050_latest.txt
