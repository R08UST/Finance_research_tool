# `backtest-data` output schema

每种 mode 输出形态不同。

## mode == `"overall"`

```jsonc
{
  "ok": true,
  "command": "backtest-data",
  "mode": "overall",
  "eval_window_days": 30,
  "result": {
    "scope": "overall",
    "total_evaluations": 200,
    "completed_count": 180,
    "win_rate_pct": 55.5,
    "direction_accuracy_pct": 62.0,
    "avg_stock_return_pct": 1.8,
    "avg_simulated_return_pct": 2.4,
    "stop_loss_trigger_rate": 0.12,
    "take_profit_trigger_rate": 0.31,
    "advice_breakdown": {"买入": 80, "持有": 60, "卖出": 40},
    "computed_at": "..."
  }
}
```

## mode == `"strategy"`

```jsonc
{
  "mode": "strategy",
  "strategy_id": "bull_trend",
  "result": {
    "supported": true,
    "win_rate_pct": 60.0, "direction_accuracy_pct": 65.0, "..."
  }
}
```

## mode == `"stock"`

```jsonc
{
  "mode": "stock",
  "stock_code": "600519",
  "result": {
    "summary": { "code", "win_rate_pct", "direction_accuracy_pct", ... },
    "recent_evaluations": [
      {"analysis_date", "operation_advice", "stock_return_pct",
       "direction_correct", "outcome", "hit_stop_loss", "hit_take_profit"}, ...
    ],
    "total": 25
  }
}
```

## mode == `"list-strategies"`

```jsonc
{
  "mode": "list-strategies",
  "strategies": [
    {"id": "bull_trend", "display_name": "默认多头趋势", "description": "...",
     "category": "trend", "required_tools": [...]},
    ...   // 共 11 个
  ]
}
```

## 特殊：`info` 不是 error

`result` 可能是 `{"info": "No fin-strategy data available... Backtest may not have been run yet."}` 表示项目里还没跑过回测。**`ok` 仍为 `true`，exit 0**。要把 info 转告用户，建议他们去运行 `main.py --fin-strategy` 或 web 端，**不要硬编结论**。

## 11 个内置策略 id（速查）

| id | 中文名 |
|---|---|
| `bull_trend` | 默认多头趋势 |
| `chan_theory` | 缠论 |
| `box_oscillation` | 箱体震荡 |
| `bottom_volume` | 底部放量 |
| `dragon_head` | 龙头策略 |
| `emotion_cycle` | 情绪周期 |
| `ma_golden_cross` | MA 金叉 |
| `one_yang_three_yin` | 一阳三阴 |
| `shrink_pullback` | 缩量回踩 |
| `volume_breakout` | 量能突破 |
| `wave_theory` | 波浪理论 |

具体内容用 `scripts/fin backtest-data --list-strategies` 查实际描述（YAML 内容可能更新）。