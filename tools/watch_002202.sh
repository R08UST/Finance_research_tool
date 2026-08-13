#!/usr/bin/env bash
# 金风科技 002202 每日收盘盯盘 — 本地定时任务
# 取数(WSL venv, akshare 可用) -> claude -p 生成带判断的分析 -> 写 markdown
set -uo pipefail

REPO="/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool"
cd "$REPO" || exit 1
PY="$REPO/.venv/bin/python"
OUTDIR="$REPO/watchlist/reports"
mkdir -p "$OUTDIR"
DATE="$(date +%F)"
OUT="$OUTDIR/002202_${DATE}.md"
LOG="$OUTDIR/run.log"
MODEL="claude-opus-4-8"

# --- trading-day guard: 03:00 跑的是"昨天"的收盘,昨日非交易日(周末/节假日)则无新数据,跳过 ---
if ! "$PY" "$REPO/tools/is_trading_day.py" 2>>"$LOG"; then
    echo "[$(date '+%F %T')] skip 002202 — 昨日非交易日,无新数据" >> "$LOG"
    exit 0
fi

echo "[$(date '+%F %T')] start" >> "$LOG"

DATA="$("$PY" -m ai_cli stock-data --codes 002202 --no-news 2>>"$LOG" | "$PY" -c '
import sys,json
try:
    d=json.load(sys.stdin); r=d["results"][0]
    t=r.get("trend",{}); q=r.get("quote",{}); v=r.get("volume",{}); p=r.get("pattern",{})
    out={"price":q.get("price"),"change_pct":q.get("change_pct"),"volume_ratio":q.get("volume_ratio"),
         "turnover_rate":q.get("turnover_rate"),"trend_status":t.get("trend_status"),
         "ma_alignment":t.get("ma_alignment"),"ma5":t.get("ma5"),"ma10":t.get("ma10"),
         "ma20":t.get("ma20"),"ma60":t.get("ma60"),"bias_ma5":t.get("bias_ma5"),
         "bias_ma20":t.get("bias_ma20"),"macd_dif":t.get("macd_dif"),"macd_dea":t.get("macd_dea"),
         "macd_bar":t.get("macd_bar"),"macd_signal":t.get("macd_signal"),"rsi_6":t.get("rsi_6"),
         "rsi_12":t.get("rsi_12"),"rsi_status":t.get("rsi_status"),"volume_ratio_5d":t.get("volume_ratio_5d"),
         "volume_ratio_vs_5d":v.get("volume_ratio_vs_5d"),"volume_status":t.get("volume_status"),
         "vol_pattern":v.get("pattern"),"patterns":[x.get("pattern") for x in (p.get("patterns") or [])]}
    print(json.dumps(out,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"stock-data parse failed: %s"%e},ensure_ascii=False))
')"

DISC="$("$PY" -m ai_cli disclosure-data --code 002202 2>>"$LOG" | "$PY" -c '
import sys,json
def walk(o):
    if isinstance(o,dict):
        for k in ("announcements","items","disclosures","list"):
            if isinstance(o.get(k),list): return o[k]
        for vv in o.values():
            r=walk(vv)
            if r: return r
    return None
try:
    d=json.load(sys.stdin); items=walk(d) or []
    rows=[{"title":a.get("title") or a.get("name"),"date":a.get("date") or a.get("ann_date") or a.get("time")} for a in items[:12] if isinstance(a,dict)]
    print(json.dumps(rows,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"disclosure parse failed: %s"%e},ensure_ascii=False))
')"

PROMPT="你是金风科技(002202)收盘盯盘助手。下面是今天($DATE)取到的数据,按 A/B/C/D 清单产出当日盯盘结论。技术参考,非投资建议。

关键生命线:前低/双底参考 ~ 22.36(2026-06-02 设定);出现更低新低则以新低为准、视前结构破坏。

A 空仓(任一命中即判A):收盘价<22.0;或 change_pct<0 且 volume_ratio>1.5(放量下跌)
B 左侧轻仓(同时满足):收盘价>22.36;volume_ratio_vs_5d<0.7 且当日收小阳/十字星(change_pct>=约-0.5%);rsi_6>25;加分:缠论底背驰
C 右侧主仓(>=2项):收盘价>ma5 且 volume_ratio>1;macd_dif>macd_dea 或 macd_bar转正/缩短;rsi_12>30且上升;收盘价>ma10
D 趋势确认:收盘价>ma20 且 ma20走平转上;macd_dif>0 且 >macd_dea

输出格式(中文,简洁):
标题:金风科技 002202 盯盘 | $DATE
1.价格 2.关键指标(MA/乖离、MACD、RSI、量能) 3.命中档位(A/B/C/D 哪个或'均未触发') 4.一句话操作提示(带止损:跌破22.0离场) 5.催化(从公告里摘回购/注销/财报) 6.数据可信度(有error就说明)

stock-data: $DATA
disclosure(近12条): $DISC"

if command -v claude >/dev/null 2>&1; then
    claude -p "$PROMPT" --model "$MODEL" > "$OUT" 2>>"$LOG"         && echo "[$(date '+%F %T')] wrote $OUT" >> "$LOG"         || echo "[$(date '+%F %T')] claude -p FAILED, see log" >> "$LOG"
else
    echo "claude CLI not found" >> "$LOG"
    { echo "# 金风科技 002202 盯盘 | $DATE (RAW, no claude)"; echo; echo '## stock-data'; echo "$DATA"; echo; echo '## disclosure'; echo "$DISC"; } > "$OUT"
fi
