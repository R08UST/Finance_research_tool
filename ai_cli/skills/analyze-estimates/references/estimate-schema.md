# estimate-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,                      // 至少一个 slot 有数据
  "command": "estimate-data",
  "as_of": "2026-05-12T14:30:00+08:00",
  "code": "600519",
  "result": {                       // null when ok=false
    "code": "600519",
    "market": "cn" | "us" | "hk",
    "as_of": "2026-05-12T14:30:00",
    "consensus": { ... },
    "revisions": { ... },
    "rating_breakdown": { ... }
  },
  "errors": [{"code": "ESTIMATE_FAILED", "message": "..."}]  // empty on success
}
```

## consensus

```jsonc
{
  "eps_current_fy": 75.2 | null,    // 当年一致预测 EPS（A 股元 / 美港股 USD/HKD）
  "eps_next_fy": 86.4 | null,       // 次年一致预测 EPS
  "revenue_current_fy": 1.6e11 | null,  // 当年一致预测营收
  "revenue_next_fy": 1.78e11 | null,
  "analyst_count": 32 | null,        // 覆盖机构 / 分析师数
  "source": "akshare:stock_profit_forecast_em" | "yfinance:info"
}
```

或者：

```jsonc
{"error": "akshare not installed"}
{"info": "symbol 600519 not in stock_profit_forecast_em result"}
```

## revisions

```jsonc
{
  "upgrades_30d": 5 | null,         // 30 天内研报上调家次
  "downgrades_30d": 1 | null,
  "eps_30d_pct": +1.2 | null,        // 当前 EPS 预测 vs 30 天前的百分比变化（美股 yfinance 才有）
  "eps_90d_pct": +4.5 | null,
  "trend": "up" | "down" | "flat" | null,
  "source": "akshare:stock_research_report_em" | "yfinance:eps_revisions"
}
```

**`trend` 计算**:
- `up`: upgrades_30d > downgrades_30d + 1
- `down`: downgrades_30d > upgrades_30d + 1
- `flat`: 两边都 > 0 但旗鼓相当
- `null`: 两边都 0

## rating_breakdown

A 股（来自 stock_research_report_em，把中文评级桶化）:

```jsonc
{
  "strong_buy": 0,    // 强烈推荐 / 强买
  "buy": 22,           // 买入 / 推荐 / 增持
  "hold": 5,           // 中性 / 持有 / 观望
  "sell": 0,           // 减持 / 回避
  "strong_sell": 0     // 卖出
}
```

美股（来自 yfinance.recommendations_summary）字段同名（驼峰转下划线）。

或者：

```jsonc
{"info": "no rating data"}
```

## 市场覆盖

| market | 数据源 | 字段完整性 |
|---|---|---|
| `cn` | akshare | consensus 一般有；revisions 看研报量；rating 大致桶化 |
| `us` | yfinance | consensus 看 yfinance 版本；revisions 较新版本才有 eps_revisions/eps_trend |
| `hk` | yfinance | 覆盖差；多半 partial |

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 至少一个 slot 有数据 |
| 1 | 所有 slot 都失败 |
| 2 | 参数错误（缺 --code） |
| 3 | 依赖缺失（akshare / yfinance 不可导入） |
