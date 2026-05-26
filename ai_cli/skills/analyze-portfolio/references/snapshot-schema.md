# `portfolio-data` snapshot + risk schema

```jsonc
{
  "ok": true,
  "command": "portfolio-data",
  "as_of": "...",
  "snapshot": {
    "as_of": "2026-04-27",
    "cost_method": "fifo",
    "currency": "CNY",
    "account_count": 1,
    "total_cash": 50000.0,
    "total_market_value": 280000.0,
    "total_equity": 330000.0,
    "realized_pnl": 12000.0,
    "unrealized_pnl": 18500.0,
    "fx_stale": false,
    "accounts": [...]                       // --include-positions 时才详细
  },
  "risk": {
    "status": "ok",
    "thresholds": { ... },                  // 告警阈值，不是当前状态
    "concentration": {
      "alert": false,
      "top_weight_pct": 12.3,
      "top_positions": [...]
    },
    "drawdown": {
      "alert": false,
      "max_drawdown_pct": 8.5,
      "current_drawdown_pct": 3.1
    },
    "stop_loss": {
      "near_alert": false,
      "triggered_count": 0,
      "near_count": 1,
      "items": [...]                        // 接近 / 触发止损的标的
    }
  },
  "errors": []
}
```

## 状态字段

CLI 把项目侧 handler 的 `{status: ok|failed|not_supported}` 翻译成 `ok/errors`：

- `status == "ok"` → `ok=true, errors=[]`，exit 0
- `status == "failed"` → `ok=false, errors[0].code="FAILED"`，exit 1
- `status == "not_supported"` → `ok=false, errors[0].code="NOT_SUPPORTED"`，exit 1

`account_count == 0` 表示用户**还没在项目里录持仓**——明确告诉用户怎么录入，不要装作"无持仓 = 空仓"。
