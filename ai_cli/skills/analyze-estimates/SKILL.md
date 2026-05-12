---
name: analyze-estimates
description: 拉个股的卖方一致预期与分析师评级修正趋势——A 股走 akshare（stock_profit_forecast_em / stock_research_report_em），美股 / 港股走 yfinance（forwardEps / eps_trend / eps_revisions / recommendations_summary）。当用户问「一致预期是多少 / 分析师最近怎么调的 / 上调下调多少家 / forward EPS / 评级买入还是卖出」时调用。返回 consensus（当年 / 次年 EPS + 营收 + 覆盖机构数）+ revisions（30 天上/下调数 + 趋势）+ rating_breakdown（买入/持有/卖出分布）。**不会**做估值或买卖判断，由 Claude 解读。**不需要 LLM_API_KEY**。
---

# 一致预期 / Analyst Estimates

**架构说明**：本 skill 是**数据层 skill**——返回卖方一致预期 + 修正趋势 + 评级桶。**不做估值结论**（那是 `analyze-valuation` 的事），**不做财报点评**（那是 `analyze-earnings` 的事）。Claude 拿这些数据回答"分析师在想什么"。

## 何时调用

**正向**：
- 「茅台一致预期是多少」/「AAPL forward EPS」
- 「分析师最近有没有上调 NVDA」/「研报评级最近怎么变」
- 「上调几家下调几家」/「一致预期上修了吗」
- 「买入评级占比多少」

**不要**：
- 「公司值多少钱」/「DCF 算一下」→ `analyze-valuation`（它会用本 skill 的 forward EPS 做相对估值）
- 「下次财报什么时候 / 这次业绩怎么样」→ `analyze-earnings`
- 「散户情绪」/「关注度」→ `analyze-sentiment`（A 股）或 `analyze-voice`（KOL × Crowd）

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# A 股
$PY -m ai_cli estimate-data --code 600519

# 美股
$PY -m ai_cli estimate-data --code NVDA

# 港股
$PY -m ai_cli estimate-data --code HK00700
```

## 退出码

- `0` 至少一个 slot 有数据
- `1` 全部 slot 都失败
- `2` 参数错误（缺 --code）
- `3` 依赖缺失（akshare / yfinance 没装）

## 输出

详细 schema 在 [references/estimate-schema.md](references/estimate-schema.md)，简要：

```json
{
  "ok": true,
  "command": "estimate-data",
  "code": "600519",
  "as_of": "2026-05-12T...",
  "result": {
    "code": "600519",
    "market": "cn",
    "consensus": {
      "eps_current_fy": 75.2,
      "eps_next_fy": 86.4,
      "revenue_current_fy": 1.6e11,
      "revenue_next_fy": 1.78e11,
      "analyst_count": 32,
      "source": "akshare:stock_profit_forecast_em"
    },
    "revisions": {
      "upgrades_30d": 5,
      "downgrades_30d": 1,
      "trend": "up",
      "source": "akshare:stock_research_report_em"
    },
    "rating_breakdown": {
      "strong_buy": 12, "buy": 15, "hold": 5, "sell": 0, "strong_sell": 0
    }
  }
}
```

任意 slot 可能是 `{"info": "..."}`（数据源没覆盖该字段）或 `{"error": "..."}`（接口挂了）。

## 你（Claude）的工作

1. **三层叠加读**：
   - **绝对水平**：consensus EPS / Revenue 给"市场预期值"
   - **变化趋势**：revisions 给"分析师方向"（上调 = 看好基本面，下调 = 业绩担忧）
   - **共识强度**：rating_breakdown 看是不是一边倒（买入占比 > 70% = 强共识 / 30-70% = 分歧）
2. **重要的是修正方向不是绝对值**——卖方共识本身已包含在股价里，**变化**才是 alpha
3. **A 股局限**：akshare 的覆盖机构数和评级口径有口径漂移，不要把"5 家上调"当成精确值，看趋势就够
4. **美股局限**：yfinance 的 eps_trend / eps_revisions 字段在不同版本里有 schema 漂移，缺值是常态
5. **港股局限**：yfinance 对港股覆盖差，consensus 多半 partial 或 error

### 红线

- ❌ 把 forward EPS 当成"未来一定能赚这么多"——这是预期不是事实
- ❌ "30 天 5 家上调"就推"股价要涨"——估值 / 流动性 / 大盘环境另算
- ❌ 看到 `rating_breakdown: {info: ...}` 就说"没人覆盖"——可能只是数据源没接进来
- ❌ A 股 ST 股 / 退市股 / 新上市 < 1 季度：分析师覆盖几乎为零，不要硬要数据
