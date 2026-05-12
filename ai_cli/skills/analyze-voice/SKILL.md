---
name: analyze-voice
description: 按 ticker / 主题在三层声音之间做交叉——KOL 层（项目 data/kol/ 已存的可信 KOL 数字日报）+ News 层（SearXNG 新闻）+ Crowd 层（A 股走 sentiment_tools 的东财热度 / 雪球粉丝 / 百度投票，美股暂 info），并算出 4 类交叉 flag：supply_chain_structural / kol_silent_crowd_loud / kol_loud_crowd_silent / kol_bullish_crowd_bearish。当用户问「NVDA 我们关注的 KOL 怎么说 / 散户和 KOL 看法一致吗 / 这只票有结构性观点吗 / 谁先看到 / 有没有逆向机会」时调用。**只读** data/kol/digest/*.json；如需更新最新数据，先跑 `python -m data_provider.kol.runner --target all`。**不需要 LLM_API_KEY**。
---

# 三层声音交叉 / Voice (KOL × News × Crowd)

**架构说明**：本 skill 是**数据型 + 交叉判断 skill**——读 KOL digest（按你的 roster 评分过的）、补 News（事实层）、补 Crowd（噪音层），然后给 4 类交叉信号。**Crowd 永远是验证层，不是决策层**。

## 何时调用

**正向**：
- 「NVDA 我们 KOL 怎么说」/「这只票 macro 那帮人有没有讲」
- 「这股票散户都在炒，我们 KOL 看吗」（→ 检 coverage gap）
- 「有没有供应链结构性的观点」（→ supply_chain_structural flag）
- 「KOL 早就看多了，散户跟上没」（→ kol_loud_crowd_silent）
- 「散户疯狂看多，我们 KOL 反着看吗」（→ kol_bullish_crowd_bearish）

**不要**：
- A 股**单纯**关注度问题 → `analyze-sentiment`（不需要交叉）
- 美股**单纯**新闻 → `analyze-stock --intel`
- KOL 当天**新拉** → 先跑 `python -m data_provider.kol.runner --target all`，本 skill 只读已存

## 调用模式 ⚠️ 高体积输出

**本 skill 单次输出 15-50 KB**（KOL `text_excerpt` 是 300 字截断 × N 条，再加 News + Crowd 三层），直接进主 context 会显著消耗对话窗口。按下表选模式：

| 场景 | 模式 |
|---|---|
| 单 ticker / 主题，用户问"怎么看" | **主 context 直接调**（默认） |
| 批量 ≥ 3 只 ticker 并行分析 | **subagent 调用** |
| 主 context 已经叠了 2+ 个其它 skill 的输出 | **subagent 调用** |
| 用户问"扫板 / 筛选谁有结构性观点" | **subagent 调用** |

**subagent 调用模板**（用 Claude Code 的 `general-purpose` agent）：

```
description: "Voice cross-layer for <TICKER>"
prompt: "
跑 `python -m ai_cli voice-data --ticker <TICKER> --days 14 [--aliases ...]`。
读完 stdout JSON 后用 ≤1000 字（中文）报告：

1. KOL 层（占大头）：
   - 每个 category 一句话总结（macro / analyst / individual / live_trading / contrarian）
   - top 2-3 条 score 最高的 KOL 给 handle + 日期 + 一句原话引用（≤80 字摘录）
   - supply_chain_keyword_hits 列出命中的关键词与次数
2. News 层：重大事件 + 日期，最多 3 条
3. Crowd 层：A 股给 em_hot_rank / 雪球粉丝 / 百度投票 三组数字；美股标 'crowd not integrated'
4. cross_signals：每个 flag 一行 type + 一句 explanation
最后给一句整体判断（结构性 vs 噪音 vs 共识 vs 分歧）。
不要返回原始 JSON。
"
```

主 Claude 拿到总结后写最终回答；想看原始 KOL 全文再 dispatch 一次 `cat data/kol/x/<handle>/<date>.json`。

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 美股
$PY -m ai_cli voice-data --ticker NVDA --days 14

# A 股（建议加中文别名，KOL 文本里大概率走中文）
$PY -m ai_cli voice-data --ticker 600519 --days 14 --aliases "茅台,贵州茅台"

# 主题（不一定是单 ticker，可以匹配关键词）
$PY -m ai_cli voice-data --ticker HBM --days 30 --aliases "高带宽,内存"
```

## 退出码

- `0` 成功（即使 KOL 层是 `info: no digest files`，整体还是 0）
- `1` handler 完全报错
- `2` 参数错误
- `3` 依赖缺失

## 输出

详细 schema 见 [references/voice-schema.md](references/voice-schema.md)。简要：

```json
{
  "ok": true,
  "result": {
    "ticker": "NVDA",
    "market": "us",
    "days": 14,
    "kol_layer": {
      "total_mentions": 12,
      "by_category": {
        "macro": [{"handle": "jukan05", "score": 18, "actions": ["hbm","capex","supply chain"], "text_excerpt": "..."}],
        "analyst": [...]
      },
      "supply_chain_keyword_hits": [{"keyword": "hbm", "count": 5}, {"keyword": "capex", "count": 3}]
    },
    "news_layer": {"items": [...], "total": 8},
    "crowd_layer": {"info": "crowd layer not yet integrated for US/HK ..."},
    "cross_signals": [
      {"type": "supply_chain_structural", "flag": "structural_take_present", "explanation": "..."}
    ]
  }
}
```

## 你（Claude）的工作

### 三层叠加读法

1. **KOL 层是信号**：按 `by_category` 顺序读，**macro 优先**（项目里专门为结构性供应链分析师设的高 trust 类）
   - `score` 高的项里 `actions` 命中 `hbm / fab / foundry / capex / scaling law / tariff / export control` 等供应链词 → 重点引用
   - 不要堆每个 KOL 一句——选 score top 3 + macro 类必引
2. **News 层是事实锚**：跟 KOL 层时间对齐
   - 如果 KOL 在某日大量讨论 + News 同日有大新闻 → 事件驱动
   - 如果 KOL 早 1-2 周 + News 才出 → KOL 领先信号
3. **Crowd 层是噪音对照**：仅 A 股有数据；美股目前是 info slot
   - 东财热度 ≤ 50 但 KOL 没人讲 → 散户在炒题材股，结构面不支持
   - 雪球粉丝高 + KOL 也讲 → 共识强，但要警惕 crowded trade

### 交叉信号解读

| flag | 含义 | 操作 |
|---|---|---|
| `supply_chain_structural` | KOL 提到 ≥ 3 个供应链关键词 | **重点引用** — 这是你 memory 偏好的结构性观点 |
| `kol_silent_crowd_loud` | KOL < 2 条 + A 股热度 top 100 | 警告：散户炒作但无可信背书；可能是 roster 漏 |
| `kol_loud_crowd_silent` | KOL ≥ 5 条 + 不在热搜 | 可能是领先信号；macro KOL 主导时尤为重要 |
| `kol_bullish_crowd_bearish` | KOL buy/long 多 + 百度看跌占多 | 逆向机会（不一定对，要看个股质地） |

### 红线

- ❌ **crowd 层永远不是决策依据** —— 散户高度看多 ≠ 该追，看空 ≠ 该卖
- ❌ KOL 数据缺失（`info: no digest files`）不等于"没人在讲" —— 是 roster 没运行
- ❌ 别把 cross_signals 的 flag 当成"动作建议"——它们是**注意点**，不是 buy/sell
- ❌ `text_excerpt` 是 300 字截断，引用前可以选择性看完整 url
- ❌ `by_category` 里 `permabull` / `contrarian` 是"指标性账户"，**反向解读**——他们说"满仓"经常是该谨慎
