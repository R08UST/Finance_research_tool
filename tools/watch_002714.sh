#!/usr/bin/env bash
# 牧原股份 002714 每日收盘盯盘 — 本地定时任务
# 取数(WSL venv, akshare 可用) -> claude -p 生成带判断的分析 -> 写 markdown
set -uo pipefail

REPO="/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool"
cd "$REPO" || exit 1
PY="$REPO/.venv/bin/python"
OUTDIR="$REPO/watchlist/reports"
mkdir -p "$OUTDIR"
DATE="$(date +%F)"
OUT="$OUTDIR/002714_${DATE}.md"
LOG="$OUTDIR/run.log"
MODEL="claude-opus-4-8"

# --- trading-day guard: 03:00 跑的是"昨天"的收盘,昨日非交易日(周末/节假日)则无新数据,跳过 ---
if ! "$PY" "$REPO/tools/is_trading_day.py" 2>>"$LOG"; then
    echo "[$(date '+%F %T')] skip 002714 — 昨日非交易日,无新数据" >> "$LOG"
    exit 0
fi

echo "[$(date '+%F %T')] start 002714" >> "$LOG"

DATA="$("$PY" -m ai_cli stock-data --codes 002714 --no-news 2>>"$LOG" | "$PY" -c '
import sys,json
try:
    d=json.load(sys.stdin); r=d["results"][0]
    t=r.get("trend",{}); q=r.get("quote",{}); v=r.get("volume",{}); p=r.get("pattern",{})
    out={"price":q.get("price"),"change_pct":q.get("change_pct"),"volume_ratio":q.get("volume_ratio"),
         "turnover_rate":q.get("turnover_rate"),"pe":q.get("pe_ratio"),"pb":q.get("pb_ratio"),
         "trend_status":t.get("trend_status"),
         "ma_alignment":t.get("ma_alignment"),"ma5":t.get("ma5"),"ma10":t.get("ma10"),
         "ma20":t.get("ma20"),"ma60":t.get("ma60"),"bias_ma5":t.get("bias_ma5"),
         "bias_ma20":t.get("bias_ma20"),"macd_dif":t.get("macd_dif"),"macd_dea":t.get("macd_dea"),
         "macd_bar":t.get("macd_bar"),"macd_signal":t.get("macd_signal"),"rsi_6":t.get("rsi_6"),
         "rsi_12":t.get("rsi_12"),"rsi_status":t.get("rsi_status"),"volume_ratio_5d":t.get("volume_ratio_5d"),
         "volume_ratio_vs_5d":v.get("volume_ratio_vs_5d"),"volume_status":t.get("volume_status"),
         "support_levels":t.get("support_levels"),"resistance_levels":t.get("resistance_levels"),
         "vol_pattern":v.get("pattern"),"patterns":[x.get("pattern") for x in (p.get("patterns") or [])]}
    print(json.dumps(out,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"stock-data parse failed: %s"%e},ensure_ascii=False))
')"

DISC="$("$PY" -m ai_cli disclosure-data --code 002714 2>>"$LOG" | "$PY" -c '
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
    rows=[{"title":a.get("title") or a.get("name"),"date":a.get("date") or a.get("ann_date") or a.get("time"),"type":a.get("type")} for a in items[:14] if isinstance(a,dict)]
    print(json.dumps(rows,ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error":"disclosure parse failed: %s"%e},ensure_ascii=False))
')"

PROMPT="你是牧原股份(002714)收盘盯盘助手。下面是今天($DATE)取到的数据,按 A/B/C/D 清单产出当日盯盘结论。技术参考,非投资建议。分析风格:结构/猪周期视角优先,技术面只是短期叠加。

锚定值(2026-06-02 设定):MA5≈37.5 / MA10≈38.0 / MA20≈40.2 / MA60≈43.6 / 上方压力≈44.68;现价下方无识别到的技术支撑。出现更低新低则以新低为准、视前结构破坏。当前处空头排列 + 黄昏之星 + 创始人秦英林卸任董事长(2026-06-02 公告)的治理交接消化期。

触发档位:
A 默认空仓/规避(任一命中):收盘价跌破前低且 support_levels 仍空;或 change_pct<0 且 volume_ratio>1.5(放量下杀);或当日有董事长交接负面/大股东减持公告。
B 左侧超跌反弹(投机, 仓位减半, 硬止损=买入价-5%, 目标只看 MA10≈38):rsi_6<20;且(volume_ratio_vs_5d 回到0.8-1.2 且当日收阳 change_pct>=约-0.5%) 或 (盘中创新低但收盘收回留长下影)。
C 右侧确认(推荐, 买入区 MA20~41, 止损 38.5, 目标 44.68;需>=3项):收盘价>=ma20(40.2);volume_ratio>1.5(放量);macd_bar转正或 macd_dif>macd_dea;rsi_12>30且上升。
D 周期面(主线, 需人工补充, 脚本数据覆盖不到的直接标注'需人工确认'):生猪均价是否企稳/创新低;能繁母猪存栏是否持续去化;玉米/豆粕成本走向;牧原月度销售简报(约每月7-9号:出栏量/商品猪均价/出栏体重)。

输出格式(中文,简洁):
标题:牧原股份 002714 盯盘 | $DATE
1.价格与估值(含PB) 2.关键指标(MA排列/乖离、MACD、RSI、量能、形态) 3.命中档位(A/B/C/D 哪个或'均未触发, 维持空仓等') 4.一句话操作提示(带止损位) 5.周期/事件催化(从公告摘:董事长交接进展、月度销售简报、减持回购、转债;猪价/能繁标注需人工确认) 6.数据可信度(有error就说明)

stock-data: $DATA
disclosure(近14条): $DISC"

if command -v claude >/dev/null 2>&1; then
    claude -p "$PROMPT" --model "$MODEL" > "$OUT" 2>>"$LOG" \
        && echo "[$(date '+%F %T')] wrote $OUT" >> "$LOG" \
        || echo "[$(date '+%F %T')] claude -p FAILED, see log" >> "$LOG"
else
    echo "claude CLI not found" >> "$LOG"
    { echo "# 牧原股份 002714 盯盘 | $DATE (RAW, no claude)"; echo; echo '## stock-data'; echo "$DATA"; echo; echo '## disclosure'; echo "$DISC"; } > "$OUT"
fi
