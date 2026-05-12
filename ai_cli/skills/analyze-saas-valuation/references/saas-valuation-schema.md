# saas-valuation-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,
  "command": "saas-valuation-data",
  "ticker": "CRM",
  "result": {
    "ticker": "CRM",
    "as_of": "2026-05-12T...",
    "metrics": { ... },
    "peer_compression": { ... },
    "peer_universe_used": ["NOW", "WDAY", ...],
    "rubric": "SaaS 估值三角...",
    "notes": [...]
  }
}
```

## metrics

```jsonc
{
  "ev_arr": 7.2 | null,            // (market_cap + debt - cash) / revenue_ttm
  "revenue_ttm": 3.85e10 | null,    // ARR 代理
  "revenue_growth_pct": 8.5 | null,
  "fcf_margin_pct": 28.4 | null,
  "operating_margin_pct": 21.2 | null,
  "rule_of_40": 36.9 | null         // revenue_growth_pct + fcf_margin_pct
}
```

## peer_compression

```jsonc
{
  "peer_count": 18,                   // 成功拉到数据的 peer 数
  "peer_median_ev_arr_current": 9.8,
  "peer_p25_ev_arr_current": 6.4,
  "peer_p75_ev_arr_current": 14.2,
  "target_percentile": 35.0,          // target 在 peer 集中的百分位（0-100）
  "target_vs_median_pct": -26.5,      // (target / median - 1) × 100
  "peer_median_ev_arr_2y_ago": null,  // 本 skill 不自动算历史
  "compression_pct": null
}
```

## peer_universe_used

实际成功拉到数据的 peer ticker 列表。可能短于默认 24 只（部分 peer 财报数据缺）。

**默认 peer 池**（按字母序）：

```text
ADBE, BILL, CRM, CRWD, DBX, DDOG, DOCN, HUBS, MDB, MNDY,
NET, NOW, OKTA, ORCL, PANW, PD, SAP, SNOW, TEAM, TWLO, VEEV,
WDAY, ZM, ZS
```

用 `--peers TICK1,TICK2,...` 覆盖。

## notes

固定 3 条 caveat：

```jsonc
[
  "ARR is approximated by revenue_ttm (yfinance doesn't expose ARR explicitly)",
  "Rule of 40 uses FCF margin; replace with operating margin if FCF unavailable",
  "peer_median is current snapshot only — historical compression requires caller to pass past peer data"
]
```

## 错误情形

| 条件 | 返回 |
|---|---|
| ticker 是 A 股代码 | `{"error": "saas-valuation-data is US-only..."}` |
| ticker 是港股 | `{"error": "saas-valuation-data is US-only"}` |
| target yfinance 拉不到 | `{"error": "yfinance failed: ..."}` |
| 全部 peer 都拉不到 | metrics 仍返回，peer_compression.peer_count = 0 |

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功（metrics 出来即算 0） |
| 1 | handler 完全失败 |
| 2 | 参数错误 |
| 3 | 依赖缺失（yfinance） |
