#!/usr/bin/env bash
# 美股/黄金机构仓位周报 — 本地定时任务(每周六上午,COT 周五盘后发布)
# 取数(WSL venv) -> claude -p 生成带判断的分析 -> 写 markdown
set -uo pipefail

REPO="/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool"
cd "$REPO" || exit 1
PY="$REPO/.venv/bin/python"
OUTDIR="$REPO/watchlist/reports"
mkdir -p "$OUTDIR"
DATE="$(date +%F)"
OUT="$OUTDIR/us_flows_${DATE}.md"
LOG="$OUTDIR/run.log"
MODEL="claude-opus-4-8"

echo "[$(date '+%F %T')] start us_flows" >> "$LOG"

DATA="$("$PY" tools/watch_us_flows.py 2>>"$LOG")"
if [ -z "$DATA" ]; then
    echo "[$(date '+%F %T')] us_flows: fetcher produced no output" >> "$LOG"
    exit 1
fi

PROMPT="你是美股/黄金机构仓位周报助手。下面是本周($DATE)取到的数据,产出中文周报。结构/资金流视角优先,不做K线分析。技术参考,非投资建议。

背景情景(用数据去证真/证伪,不要预设立场):
黄金 2026-01 见顶 ~5600 后回撤。持有人情景:B浪反弹至 4800-5000,之后大C浪深跌。
该情景成立需要:①managed money 净多头持续高位提供下跌燃料 ②GLD 持仓趋势性流出(结构性买家撤退) ③实际利率走高。
反驳信号:金价跌但 GLD 持仓企稳/回流;managed money 净多头已降至历史低位(空头燃料耗尽)。

数据说明:
- cot_gold_mm: CFTC COT 黄金 managed money 多空/净头寸,近8周,张数。参考水位:净多 <5万 极端悲观,10万上下中性,>20万 拥挤。
- cot_es_tff: 标普500 E-mini TFF 报告,asset_mgr_net(长线机构)/lev_funds_net(对冲基金,通常为负因基差交易),看边际变化而非绝对值。
- gld_holdings: SPDR GLD 持仓(吨),日频近15条。
- comex_gold: COMEX 金价摘要(收盘/5日/20日涨跌/距52周高点回撤)。

输出格式(中文,简洁):
标题:美股/黄金机构仓位周报 | $DATE
1. 黄金仓位:MM净多头本周变化与水位判断(拥挤/中性/悲观),GLD持仓近两周净流向
2. 金价位置:收盘、回撤、与 4800-5000 B浪目标区的距离
3. B/C浪情景校验:本周数据支持还是削弱该情景,一句话结论
4. 美股仓位:asset_mgr/lev_funds 净头寸边际变化,有无异常(如快速去杠杆)
5. 提醒:未接入的盲区(央行购金月报-世界黄金协会手动查;BofA FMS/GS Prime Book 看媒体转述)
6. 数据可信度:有 error 字段就注明哪路数据缺失,别硬编

data: $DATA"

raw_fallback() {
    { echo "# 美股/黄金机构仓位周报 | $DATE (RAW, claude 不可用: $1)"; echo; echo '```json'; echo "$DATA"; echo '```'; } > "$OUT"
}

if command -v claude >/dev/null 2>&1; then
    if claude -p "$PROMPT" --model "$MODEL" > "$OUT" 2>>"$LOG" && ! grep -q 'API Error' "$OUT"; then
        echo "[$(date '+%F %T')] wrote $OUT" >> "$LOG"
    else
        echo "[$(date '+%F %T')] claude -p FAILED, wrote RAW fallback" >> "$LOG"
        raw_fallback "claude -p 失败(多半是 WSL 里 claude 认证过期,跑一次 claude login)"
    fi
else
    echo "claude CLI not found" >> "$LOG"
    raw_fallback "claude CLI not found"
fi
