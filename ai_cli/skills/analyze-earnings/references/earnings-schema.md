# earnings-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,
  "command": "earnings-data",
  "code": "600519",
  "result": {
    "code": "600519",
    "market": "cn" | "us" | "hk",
    "as_of": "2026-05-12T14:30:00",
    "mode": "preview" | "recap" | "between",
    "next_earnings_date": "2026-04-29" | null,
    "last_earnings_date": "2026-01-30" | null,
    "days_until": 5 | null,         // null = no future date found
    "days_since": 102 | null,
    "calendar_source": "akshare:stock_yysj_em" | "yfinance:earnings_dates" | null,
    "consensus": {"info": "see analyze-estimates for consensus EPS / revenue"},
    "preview": { ... } | null,
    "recap": { ... } | null,
    "rubric": "..."                  // 模式对应的解读指引
  },
  "errors": []
}
```

## preview slot（仅 preview 模式）

### A 股

```jsonc
{
  "company_guidance_summary": "预计 Q1 净利润同比增长 12-18%" | null,
  "report_period": "2026-Q1" | null,
  "source": "akshare:stock_yjyg_em"
}
```

公司预告是**强制披露**的 —— 触发条件：净利润同比 ±50% 或亏损或扭亏。没发预告 = 没踩阈值，是中性信号。

### 美股 / 港股

```jsonc
{"info": "yfinance preview: see consensus from analyze-estimates"}
```

yfinance 在 preview 期没专门字段，consensus 走 `analyze-estimates`。

## recap slot（仅 recap 模式）

### A 股

```jsonc
{
  "report_period": "2026-Q1",
  "revenue": 4.2e10,
  "revenue_yoy_pct": 12.5,
  "net_profit": 1.8e10,
  "net_profit_yoy_pct": 15.8,
  "eps": 4.5,
  "roe": 8.2,
  "source": "akshare:stock_yjbb_em"
}
```

任一字段可能为 `null`（数据源没填）。

### 美股 / 港股

```jsonc
{
  "last_reported_eps": 1.85,
  "last_eps_estimate": 1.72,
  "last_surprise_pct": 7.56,
  "source": "yfinance:earnings_dates"
}
```

## consensus slot

固定为 pointer：

```jsonc
{"info": "see analyze-estimates for consensus EPS / revenue"}
```

Claude 应再调 `analyze-estimates --code <X>` 拿 consensus，避免本 skill 重复同样的接口。

## mode = between

```jsonc
{
  "mode": "between",
  "preview": null,
  "recap": null,
  "rubric": "between mode: 距上次 / 下次财报都 > 14 天，无 imminent event"
}
```

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功（即使 between 模式，只要日历查到也算成功） |
| 1 | handler 报错（calendar 完全查不到 + 模式无法判断） |
| 2 | 参数错误（缺 --code） |
| 3 | 依赖缺失（akshare / yfinance 不可导入） |
