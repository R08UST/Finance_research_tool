#!/usr/bin/env bash
# 拓普集团 601689 每日收盘盯盘 — 本地定时任务
# 取数(WSL venv, akshare 可用) -> claude -p 生成带判断的分析 -> 写 markdown
set -uo pipefail

REPO="/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool"
cd "$REPO" || exit 1
PY="$REPO/.venv/bin/python"
OUTDIR="$REPO/watchlist/reports"
mkdir -p "$OUTDIR"
DATE="$(date +%F)"
OUT="$OUTDIR/601689_${DATE}.md"
LOG="$OUTDIR/run.log"
MODEL="claude-opus-4-8"

# --- trading-day guard: 03:00 跑的是"昨天"的收盘,昨日非交易日(周末/节假日)则无新数据,跳过 ---
if ! "$PY" "$REPO/tools/is_trading_day.py" 2>>"$LOG"; then
    echo "[$(date '+%F %T')] skip 601689 — 昨日非交易日,无新数据" >> "$LOG"
    exit 0
fi

echo "[$(date '+%F %T')] start 601689" >> "$LOG"

DATA="$("$PY" -m ai_cli stock-data --codes 601689 --no-news 2>>"$LOG" | "$PY" -c '
import sys,json
try:
    d=json.load(sys.stdin); r=d["results"][0]
    t=r.get("trend",{}); q=r.get("quote",{}); v=r.get("volume",{}); p=r.get("pattern",{}); c=r.get("chip",{})
    out={"price":q.get("price"),"change_pct":q.get("change_pct"),"volume_ratio":q.get("volume_ratio"),
         "turnover_rate":q.get("turnover_rate"),"pe":q.get("pe_ratio"),"pb":q.get("pb_ratio"),
         "trend_status":t.get("trend_status"),"ma_alignment":t.get("ma_alignment"),
         "ma5":t.get("ma5"),"ma10":t.get("ma10"),"ma20":t.get("ma20"),"ma60":t.get("ma60"),
         "bias_ma5":t.get("bias_ma5"),"bias_ma20":t.get("bias_ma20"),"macd_dif":t.get("macd_dif"),
         "macd_dea":t.get("macd_dea"),"macd_bar":t.get("macd_bar"),"macd_signal":t.get("macd_signal"),
         "rsi_6":t.get("rsi_6"),"rsi_12":t.get("rsi_12"),"rsi_status":t.get("rsi_status"),
         "volume_ratio_5d":t.get("volume_ratio_5d"),"volume_ratio_vs_5d":v.get("volume_ratio_vs_5d"),
         "volume_status":t.get("volume_status"),"vol_pattern":v.get("pattern"),
         "patterns":[x.get("pattern") for x in (p.get("patterns") or [])],
         "chip_profit_ratio":c.get("profit_ratio"),"chip_avg_cost":c.get("avg_cost"),
         "chip_90_low":c.get("cost_90_low"),"chip_90_high":c.get("cost_90_high")}
    print(json.dumps(out,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"stock-data parse failed: %s"%e},ensure_ascii=False))
')"

DISC="$("$PY" -m ai_cli disclosure-data --code 601689 --days 30 --limit 30 2>>"$LOG" | "$PY" -c '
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
    rows=[{"title":a.get("title") or a.get("name"),"date":a.get("date") or a.get("ann_date") or a.get("time")} for a in items[:15] if isinstance(a,dict)]
    print(json.dumps(rows,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"disclosure parse failed: %s"%e},ensure_ascii=False))
')"

SENT="$("$PY" -m ai_cli sentiment-data --code 601689 2>>"$LOG" | "$PY" -c '
import sys,json
try:
    d=json.load(sys.stdin); s=(d.get("result") or {}).get("signals",{})
    print(json.dumps(s,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"sentiment parse failed: %s"%e},ensure_ascii=False))
')"

PROMPT="你是拓普集团(601689)收盘盯盘助手。下面是今天($DATE)取到的数据,按 A/B/C/D 清单产出当日盯盘结论。技术参考,非投资建议。偏好结构/供应链视角(机器人执行器放量节奏是主线),技术面只是短期叠加。

关键生命线:双底/前低 ~ 54.93,收盘跌破 54.5 视为双底失效、无条件离场。出现更低新低则以新低为准、视前结构破坏。
核心多空变量:机器人执行器季度收入能否从'千万级'跳到'亿级'(2025全年仅1359万)——这是39x PE 溢价的最大空头论据,也是趋势反转的真信号。

买入触发档(全部满足才动):
A 试仓(2-3成):收盘价在 60-64 且 站回 MA5(收盘>ma5) 且 不创新低;最好放量(volume_ratio>1)。止损:收盘跌破 59。
B 主力仓(3-4成):收盘价回踩 57-59(筹码下沿+双底)且 缩量企稳(volume_ratio_vs_5d<0.7,无放量破位)。止损:收盘跌破 54.5。
C 右侧加注(剩余):二选一—①放量收盘破 67(站上ma20且volume_ratio>1.5);②机器人执行器实质放量/定点公告。
D 风控/降力度:出现大股东减持公告;或 H股发行有稀释性进展;或 收盘跌破 54.5(生死线)。

输出格式(中文,简洁):
标题:拓普集团 601689 盯盘 | $DATE
1.价格与涨跌 2.关键指标(MA/乖离、MACD、RSI、量能、筹码盈利盘%与平均成本) 3.命中档位(A/B/C/D 哪个或'均未触发',说明差什么条件) 4.一句话操作提示(带止损:跌破54.5离场) 5.催化(从公告里摘:执行器/泰国工厂/Optimus定点/H股/减持;从情绪看东财热度+百度看涨%是否极端) 6.数据可信度(有error就说明,别硬编)

stock-data: $DATA
disclosure(近30天): $DISC
sentiment: $SENT"

if command -v claude >/dev/null 2>&1; then
    claude -p "$PROMPT" --model "$MODEL" > "$OUT" 2>>"$LOG" \
        && echo "[$(date '+%F %T')] wrote $OUT" >> "$LOG" \
        || echo "[$(date '+%F %T')] claude -p FAILED, see log" >> "$LOG"
else
    echo "claude CLI not found" >> "$LOG"
    { echo "# 拓普集团 601689 盯盘 | $DATE (RAW, no claude)"; echo; echo '## stock-data'; echo "$DATA"; echo; echo '## disclosure'; echo "$DISC"; echo; echo '## sentiment'; echo "$SENT"; } > "$OUT"
fi
