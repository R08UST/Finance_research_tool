---
name: analyze-earnings
description: 财报前瞻 / 复盘 skill。CLI 按"距下次 / 上次财报日"自动切换：< 14 天走 preview（拉 A 股业绩预告 stock_yjyg_em 或美股一致预期），刚出 < 14 天走 recap（拉 A 股 stock_yjbb_em 季度报表 或美股 surprise %），中间走 between。当用户问「茅台下次财报什么时候 / 这次业绩怎么样 / 财报点评 / 一季报点评 / 业绩预告 / 业绩快报」时调用。**复用** analyze-disclosure 的财报日 + analyze-estimates 的一致预期。**不需要 LLM_API_KEY**，财报点评 / 一致预期落差解读由 Claude 写。
---

# 财报前瞻 / 复盘 / Earnings

**架构说明**：本 skill 是**方法论 skill**——CLI 按"距财报日"自动切 preview / recap 模式，返回模式标记 + 数据切片 + rubric。**点评由 Claude 套 rubric 写**。consensus 字段是 pointer，让你回头调 `analyze-estimates`。

## 何时调用

**正向**：
- 「茅台下次财报什么时候」/「业绩预告出了吗」/「这次一季报怎么样」
- 「业绩超预期还是不及预期」/「财报后股价怎么走的」
- 「YoY / QoQ 增速」/「营收和利润同比多少」
- 「茅台业绩快报已经出了对吧，简单评一下」

**不要**：
- 「一致预期 / 分析师评级」→ `analyze-estimates`（本 skill 不重复拉，给 pointer）
- 「估值合不合理」→ `analyze-valuation`
- 「这家公司最近有什么公告」→ `analyze-disclosure`

## 模式自动切换

| 距下次财报日 | 距上次财报日 | mode |
|---|---|---|
| `≤ 14 天` | — | `preview` |
| — | `≤ 14 天` | `recap` |
| 都 > 14 天 | 都 > 14 天 | `between` |

可用 `--mode preview` / `--mode recap` 强制覆盖。

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# auto 模式（默认）
$PY -m ai_cli earnings-data --code 600519

# 强制 preview
$PY -m ai_cli earnings-data --code 600519 --mode preview

# 美股
$PY -m ai_cli earnings-data --code AAPL
```

## 退出码

- `0` 成功
- `1` handler 报错
- `2` 参数错误
- `3` 依赖缺失

## 输出

详细 schema 见 [references/earnings-schema.md](references/earnings-schema.md)。简要：

```json
{
  "ok": true,
  "command": "earnings-data",
  "code": "600519",
  "result": {
    "market": "cn",
    "mode": "preview",
    "next_earnings_date": "2026-04-29",
    "last_earnings_date": "2026-01-30",
    "days_until": 5,
    "days_since": 102,
    "consensus": {"info": "see analyze-estimates for consensus EPS / revenue"},
    "preview": {
      "company_guidance_summary": "预计 Q1 营收 yoy +12% ~ +18%",
      "report_period": "2026-Q1",
      "source": "akshare:stock_yjyg_em"
    },
    "recap": null,
    "rubric": "preview 重点：① 一致预期 ② 公司预告 ③ 季节性 / YoY ④ 修正方向"
  }
}
```

## 你（Claude）的工作

### preview 模式

1. **必跑 `analyze-estimates`** 拿 consensus EPS / Revenue + revisions.trend
2. **公司预告（A 股 `company_guidance_summary`）** vs **卖方一致预期** 是不是一致
   - 公司预告高于一致 → 大概率超预期（买盘可能提前埋伏）
   - 公司预告低于一致 → 风险事件
   - A 股**强制披露阈值**：净利润同比 ±50% 或亏损必须发预告；没发就是没踩线
3. **历史季节性**：拿 `analyze-stock` 的 history 看上一年同期股价反应
4. **修正方向**：30 天上调 / 下调家数（来自 estimates.revisions）

### recap 模式

1. **实际数 vs 一致预期**：surprise % = (actual - consensus) / consensus
   - A 股拿 `recap.revenue / net_profit / eps`，consensus 走 `analyze-estimates`
   - 美股 `last_surprise_pct` 已经算好
2. **YoY / QoQ**：A 股 `revenue_yoy_pct` / `net_profit_yoy_pct` 已经给
3. **财报后股价 3 / 7 / 14 天反应**：拿 `analyze-stock --days 30` 看
4. **驱动因素**：营收驱动 vs 利润率驱动；如果营收 yoy 微正但净利大涨 → 看费用结构 / 一次性损益

### between 模式

直接告诉用户"距上次 / 下次财报都 > 14 天，最近无 earnings event"，并建议看 `analyze-stock` / `analyze-disclosure` 找其他催化。

### 红线

- ❌ A 股公司业绩预告**不等于** consensus —— 预告是公司自己说的，consensus 是卖方
- ❌ recap 模式只看实际数不看 consensus 落差——**关键看 surprise**，不看绝对值
- ❌ 财报前买入"押超预期"不是本 skill 的事——本 skill 只描述事实
- ❌ 港股财报点评数据稀疏，多半 partial，不要硬撑
- ❌ 单季度爆雷不代表全年差——看是不是 one-off
