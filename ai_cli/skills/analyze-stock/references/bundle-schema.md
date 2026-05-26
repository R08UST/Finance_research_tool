# `stock-data` bundle schema (按 `kind` 分形)

每个 result 都有 `kind` 字段，取值 `stock` / `etf` / `fund`，**先看 kind 再读字段**。不同 kind 的字段集不同。

## kind == `"stock"` — 普通个股

```jsonc
{
  "code": "600519",
  "kind": "stock",
  "quote":   { 实时行情：price, change_pct, pe_ratio, pb_ratio, total_mv, ... },
  "history": { K 线：data[{date, open, high, low, close, volume, ma5/10/20, pct_chg}, ...] },
  "trend":   { ⭐已计算：trend_status, ma_alignment, ma5/10/20/60, bias_*, volume_status,
               macd_dif/dea/bar/status, rsi_6/12/24, support_levels, resistance_levels,
               buy_signal, signal_score, signal_reasons, risk_factors },
  "volume":  { volume_trend, volume_price_corr, pattern, ratio_vs_5d/20d },
  "pattern": { patterns: [{pattern, type, strength, desc}, ...] },
  "info":    { pe_ratio, pb_ratio, belong_boards: [{name, code}, ...], fundamental_context },
  "chip":    { 筹码分布 或 error },
  "capital_flow": { main_net_inflow, inflow_5d/10d 或 error },
  "liquidity": {
    "avg_amount_20d", "avg_amount_60d",            // 日均成交额（元）
    "turnover_rate_proxy_20d",                     // 当日成交量 / 20d 均值
    "amihud_illiquidity",                          // mean(|r| / amount) * 1e6
    "extreme_volume_days_30d",                     // 近 30 天超 2× 均量天数
    "shrunk_volume_days_30d",                      // 近 30 天 < 0.5× 均量天数
    "impact_cost_bp_estimate"                      // 单日 |r| / vol_ratio × 10000 (bp)
  },
  "correlation": {                                 // 仅 --correlation 时存在
    "self": { "annualized_vol", "max_drawdown" },
    "benchmarks": {
      "000300": {
        "full_corr", "beta", "downside_beta",
        "rolling_corr": {
          "r20": {"latest", "min", "max", "mean"},
          "r60": {"latest", "min", "max", "mean"}
        },
        "overlap_days"
      },
      "000905": { ... },
      "000001": { ... }
    },
    "benchmark_ids": ["000300", "000905", "000001"]   // 美股则 ["SPY", "QQQ"]
  },
  "news":    { results: [{title, snippet, url, published_date}] }   // --no-news 时无
  "intel":   { report, dimensions: { 机构分析, 风险, 公告, 业绩预期, ... } }  // --intel 时才有
}
```

## kind == `"etf"` — A 股 ETF / LOF

字段集与 stock 基本相同（**OHLCV 完整**，技术分析全套可用），但是：

- `info.pe_ratio` / `info.pb_ratio` / `info.belong_boards` 通常空 — ETF 没有个股估值/板块归属
- `chip` / `capital_flow` 大概率 `error: not_supported`
- `liquidity` 一定有；`correlation` 取决于是否传 `--correlation`
- **额外四个 ETF 专属 slot**（自动加，无需 flag）：

```jsonc
{
  "nav": {
    "name",                     // 基金简称
    "nav",                      // 单位净值
    "iopv",                     // 实时估值
    "discount_rate_pct",        // 场内 vs IOPV 折价率（%）
    "nav_history": [{"date", "nav", "cum_nav"}, ...]
  },
  "premium": {
    "price",                    // 场内最新成交价
    "iopv",
    "premium_pct",              // (price - iopv) / iopv * 100；正 = 溢价；负 = 折价
    "discount_rate_pct"
  },
  "tracking_error": {
    "benchmark",                // 内置猜测：510300→000300, 510500→000905, 513100→QQQ ...
    "tracking_error_annualized",  // stdev(diff) * sqrt(252)，宽基通常 < 0.5%
    "overlap_days",
    "mean_diff_daily"
  },
  "share_flow": {
    "latest_shares",            // 最新份额
    "share_change_window",      // 30 天份额变化（正 = 净申购）
    "window_days",              // 30
    "source"                    // akshare:fund_etf_fund_daily_em / hist_em
  }
}
```

每个 ETF slot 都可能是 `{"error": "..."}` 或 `{"info": "..."}`（akshare 没收录 / 接口名换了）；不会因此影响其它 slot。

## kind == `"fund"` — 开放式基金（519/110/070/...）

```jsonc
{
  "code": "519066",
  "kind": "fund",
  "info": {
    "name", "full_name", "type",        // 如 "混合型-灵活配置" / "QDII-混合"
    "scale",                            // "38.39亿" / "95.44亿"
    "manager", "company",
    "inception_date",
    "strategy", "objective", "benchmark"
  },
  "nav": {
    "rows": 60,
    "latest_date", "latest_unit_nav",
    "returns_pct": { "1d", "1w", "1m", "3m", "6m", "1y" },   // 百分比
    "data": [{"date", "unit_nav", "daily_return_pct"}, ...]
  },
  "holdings": {
    "as_of_quarter": "2026年1季度股票投资明细",
    "top_n": 10,
    "top_holdings_weight_total_pct": 30.48,
    "top_holdings": [{"stock_code", "stock_name", "weight_pct"}, ...]
  }
}
```

**注意**：`fund` 没有 `quote / history / trend / volume / pattern / chip / capital_flow / news / intel` —— 不要去找这些字段，开放式基金不存在 OHLCV / 实时报价。

## 错误模型

每个数据 slot 单独 fallback。失败的 slot 返回 `{"error": "..."}`，bundle 仍发出。整体 `errors[]` 只在某只代码**所有**slot 都失败时填入：

```jsonc
{
  "ok": false,
  "results": [...],
  "errors": [
    {"code": "NO_DATA", "stock": "BADCODE", "kind": "stock", "message": "..."}
  ]
}
```
