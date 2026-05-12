# valuation-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,
  "command": "valuation-data",
  "code": "600519",
  "result": {
    "code": "600519",
    "market": "cn" | "us" | "hk",
    "as_of": "2026-05-12T14:30:00",
    "current_price": 1685.0 | null,
    "methods": {
      "dcf": { ... } | {"info": ...} | {"error": ...},
      "relative": { ... } | {"info": ...} | {"error": ...},
      "sotp": { ... }   // 默认 info: not applicable
    }
  },
  "errors": []
}
```

## methods.dcf

成功路径：

```jsonc
{
  "rubric": "DCF 三段...",
  "inputs": {
    "fcf_ttm": 5.2e10,
    "growth_5y_base": 0.08,
    "terminal_g": 0.025,
    "wacc_base": 0.09,
    "shares_outstanding": 1.256e9,
    "net_cash": 0.0
  },
  "scenarios": {
    "bear": {"ev": ..., "equity_value": ..., "per_share": 1280, "growth_5y_used": 0.03, "wacc_used": 0.11},
    "base": {"ev": ..., "equity_value": ..., "per_share": 1820, "growth_5y_used": 0.08, "wacc_used": 0.09},
    "bull": {"ev": ..., "equity_value": ..., "per_share": 2350, "growth_5y_used": 0.13, "wacc_used": 0.07}
  }
}
```

输入缺失：

```jsonc
{
  "rubric": "DCF 三段...",
  "info": "insufficient inputs: fcf_ttm missing or non-positive"
}
```

**Scenario 微扰参数**:
- bear: g - 5%, WACC + 2%
- base: 默认 g = 8%, WACC = 9%
- bull: g + 5%, WACC - 2%
- 最低 WACC = 4%（数值稳定）；最低 g = -5%（避免奇异）

**`per_share` = null** 时表示 shares_outstanding 拉不到（不影响 EV 输出）。

## methods.relative

```jsonc
{
  "rubric": "相对估值...",
  "peer_universe": [],                 // 暂时为空，后续按行业自动填
  "current_pe": 28.5,
  "peer_median_pe": 24.0,
  "current_pb": 9.2,
  "peer_median_pb": 5.5,
  "implied_price_pe": 1420.0 | null,    // forward_eps × peer_median_pe
  "implied_price_pb": 1010.0 | null,    // BVPS × peer_median_pb
  "pe_premium_pct": 18.7 | null,         // (current_pe / peer_median_pe - 1) × 100
  "pb_premium_pct": 67.3 | null
}
```

或：

```jsonc
{"info": "insufficient peer/consensus inputs for relative valuation"}
```

## methods.sotp

默认返回：

```jsonc
{
  "rubric": "SOTP 适用于多业务集团...",
  "info": "SOTP not applicable: no segments provided (single-segment business or data unavailable)"
}
```

本 skill **不自动**做 SOTP，需 Claude 手工建模后由 `valuation_service.sotp_triangulate()` 算 sum。

## 各 market 数据源覆盖

| market | DCF inputs | Relative inputs |
|---|---|---|
| `cn` | akshare `stock_financial_abstract`（FCF）+ `stock_individual_info_em`（shares/price） | akshare `stock_individual_info_em`（PE/PB） + `stock_industry_pe_ratio_cninfo`（行业中位） |
| `us` | yfinance `info`（freeCashflow / sharesOutstanding / netCash） | yfinance `info`（trailingPE / forwardPE / priceToBook / forwardEps） |
| `hk` | yfinance（覆盖差，多半 partial） | yfinance |

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 至少一个 method 返回了非 error 字段 |
| 1 | handler 完全失败 |
| 2 | 参数错误 |
| 3 | 依赖缺失 |
