#!/usr/bin/env bash
# 拓普集团 601689 每日收盘盯盘 — 本地定时任务
# 取数: 单次 `bundle --profile watch --detail full` -> YAML 规则引擎评估
# 静默日(needs_agent_review=false): 直接写确定性简报，不调用 claude -p
# 需复核日(needs_agent_review=true) 或显式 --force-llm: 才调用 claude -p
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO" || exit 1
PY="$REPO/.venv/bin/python"
OUTDIR="$REPO/watchlist/reports"
mkdir -p "$OUTDIR"
DATE="${WATCH_DATE:-$(date +%F)}"
OUT="$OUTDIR/601689_${DATE}.md"
LOG="$OUTDIR/run.log"
MODEL="claude-opus-4-8"
RULE="$REPO/watchlist/rules/601689_拓普集团.yaml"
FORCE_LLM=0
SKIP_TRADING_GUARD=0

for arg in "$@"; do
    case "$arg" in
        --force-llm) FORCE_LLM=1 ;;
        --skip-trading-guard) SKIP_TRADING_GUARD=1 ;;
        *) echo "unknown arg: $arg" >&2; exit 2 ;;
    esac
done

# --- trading-day guard: 03:00 跑的是"昨天"的收盘,昨日非交易日(周末/节假日)则无新数据,跳过 ---
if [ "$SKIP_TRADING_GUARD" != "1" ]; then
    if ! "$PY" "$REPO/tools/is_trading_day.py" 2>>"$LOG"; then
        echo "[$(date '+%F %T')] skip 601689 — 昨日非交易日,无新数据" >> "$LOG"
        exit 0
    fi
fi

echo "[$(date '+%F %T')] start 601689 force_llm=$FORCE_LLM" >> "$LOG"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
BUNDLE="$TMP_DIR/bundle_601689.json"
EVAL="$TMP_DIR/eval_601689.json"
BRIEF="$TMP_DIR/brief_601689.md"

# 1) 单次 bundle（quote + history + trend + chip + disclosure + sentiment）
if ! "$PY" -m ai_cli bundle --profile watch --codes 601689 --detail full > "$BUNDLE" 2>>"$LOG"; then
    echo "[$(date '+%F %T')] bundle FAILED, see log" >> "$LOG"
    exit 1
fi
if [ ! -s "$BUNDLE" ]; then
    echo "[$(date '+%F %T')] bundle empty, see log" >> "$LOG"
    exit 1
fi

# 2) 规则引擎评估（JSON；exit 0=静默 / 10=需复核 / 其他=错误）
"$PY" "$REPO/tools/run_watch_rule.py" --rule "$RULE" --bundle "$BUNDLE" --json \
    > "$EVAL" 2>>"$LOG"
EVAL_RC=$?
if [ "$EVAL_RC" != "0" ] && [ "$EVAL_RC" != "10" ]; then
    echo "[$(date '+%F %T')] run_watch_rule FAILED rc=$EVAL_RC, see log" >> "$LOG"
    exit 1
fi

NEEDS_REVIEW="$("$PY" -c '
import json,sys
try:
    d=json.load(open(sys.argv[1],encoding="utf-8"))
    print("true" if d.get("needs_agent_review") else "false")
except Exception:
    print("true")
' "$EVAL")"

# 3) 确定性简报（同一 bundle 输出稳定；静默日直接写盘）
"$PY" "$REPO/tools/run_watch_rule.py" --rule "$RULE" --bundle "$BUNDLE" > "$BRIEF" 2>>"$LOG"

if [ "$NEEDS_REVIEW" = "false" ] && [ "$FORCE_LLM" != "1" ]; then
    cp "$BRIEF" "$OUT"
    echo "[$(date '+%F %T')] quiet needs_agent_review=false -> deterministic brief $OUT (no claude)" >> "$LOG"
    exit 0
fi

# 4) 仅需复核（或 --force-llm）时调用 claude -p
BRIEF_CONTENT="$(cat "$BRIEF")"
PROMPT="你是拓普集团(601689)收盘盯盘助手，今日 $DATE。下面是本地规则引擎已确定性算好的评估简报（TRIGGERED/NOT_TRIGGERED/PENDING/PENDING_VERIFY/UNKNOWN + 假设 overdue/challenged + 数据质量 + review_reasons）。

请基于这份简报写一份简洁中文盯盘报告（markdown）：
- 偏好结构/供应链视角：机器人执行器放量节奏是主线，技术面只是短期叠加；
- 关键生死线 54.5，不得改动阈值；不得编造简报里没有的数字，UNKNOWN 就如实说数据缺失；
- 公告命中/澄清/否认类只标待核查，不自动确认订单或基本面；
- 必须覆盖：1) 价格与关键位 2) 触发器命中/接近情况 3) 公告与基本面催化/风险 4) 假设复核（overdue/challenged 要列出） 5) 数据质量/缺口 6) 一句话操作提示（技术参考，非投资建议）。

=== 规则引擎确定性简报 ===
$BRIEF_CONTENT
=== 简报结束 ==="

if command -v claude >/dev/null 2>&1; then
    if claude -p "$PROMPT" --model "$MODEL" > "$TMP_DIR/claude_out.md" 2>>"$LOG" \
        && [ -s "$TMP_DIR/claude_out.md" ]; then
        cp "$TMP_DIR/claude_out.md" "$OUT"
        echo "[$(date '+%F %T')] wrote agent-reviewed report $OUT (reason=needs_agent_review:$NEEDS_REVIEW force_llm:$FORCE_LLM)" >> "$LOG"
    else
        cp "$BRIEF" "$OUT"
        printf '\n> ⚠ claude -p 调用失败，以上为确定性规则简报兜底。\n' >> "$OUT"
        echo "[$(date '+%F %T')] claude -p FAILED, wrote deterministic brief fallback $OUT" >> "$LOG"
    fi
else
    cp "$BRIEF" "$OUT"
    printf '\n> ⚠ claude CLI 未安装，以上为确定性规则简报兜底。\n' >> "$OUT"
    echo "[$(date '+%F %T')] claude CLI not found, wrote deterministic brief fallback $OUT" >> "$LOG"
fi
