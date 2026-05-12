# options-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,
  "command": "options-data",
  "ticker": "AAPL",
  "strategy": "covered_call",
  "result": {
    "ticker": "AAPL",
    "strategy": "covered_call",
    "expiry": "2026-06-21",
    "underlying_price": 195.5,
    "available_expiries": ["2026-05-17", "2026-05-24", ...],
    "params": { ... },
    "payoff_curve": [ ... ],
    "break_even": [...],
    "max_profit": float | null,
    "max_loss": float | null,
    "legs": { ... },
    "warnings": [],
    "rubric": "...",
    "as_of": "2026-05-12T..."
  }
}
```

## 8 个策略的 params 形状

### covered_call

```jsonc
{"underlying_price": 195.5, "strike": 200, "premium": 4.6}
```

### cash_secured_put

```jsonc
{"underlying_price": 195.5, "strike": 190, "premium": 3.2}
```

### vertical_call

```jsonc
{
  "strike_long": 200, "strike_short": 210,
  "premium_long": 4.6, "premium_short": 1.8,
  "net_debit": 2.8
}
```

### vertical_put

```jsonc
{
  "strike_long": 195, "strike_short": 185,
  "premium_long": 3.5, "premium_short": 1.2,
  "net_debit": 2.3
}
```

### straddle

```jsonc
{
  "strike": 195,
  "premium_call": 4.2, "premium_put": 3.9,
  "total_premium": 8.1
}
```

### strangle

```jsonc
{
  "strike_call": 200, "strike_put": 190,
  "premium_call": 2.5, "premium_put": 2.1,
  "total_premium": 4.6
}
```

### collar

```jsonc
{
  "underlying_price": 195.5,
  "strike_put": 190, "strike_call": 210,
  "premium_put": 3.2, "premium_call": 1.8,
  "net_premium": 1.4
}
```

### iron_condor

```jsonc
{
  "K_short_put": 480, "K_long_put": 490,
  "K_long_call": 540, "K_short_call": 550,
  "net_credit": 3.2
}
```

## payoff_curve

```jsonc
[
  {"underlying": 175.0, "pnl": -15.9},
  {"underlying": 177.0, "pnl": -13.9},
  ...,
  {"underlying": 215.0, "pnl": 9.1}
]
```

- 网格点数：41 (单腿) / 41 (vertical) / 41 (straddle 用 width=40%) / 41 (strangle 用 width=45%) / 41 (iron condor 用 width=35%)
- pnl 是**每股**（per-share，对应一个 100-share 合约的 1/100）
- 多腿策略 pnl 已合并

## break_even / max_profit / max_loss

- `break_even`: 列表（单腿一般 1 个；straddle / iron_condor 一般 2 个）
- `max_profit`: `null` = 无限上行（straddle）
- `max_loss`: `null` = 无限下行（裸 short call 等）；个别策略给 `max_loss_at_zero`（covered call / cash_secured_put）

## legs

每个 leg 直接给 yfinance 原始 row（含 strike / bid / ask / lastPrice / volume / openInterest / impliedVolatility / inTheMoney 等）。

## warnings

```jsonc
[
  "call leg: low liquidity: openInterest=12, volume=3"
]
```

低流动性 = OI < 50 且 volume < 50 时触发。

## 错误情形

| 条件 | 返回 |
|---|---|
| 缺必填 strike | `{"error": "<strategy> requires --strike"}` |
| ticker 无期权链 | `{"error": "no option chain available for ..."}` |
| expiry 不存在 | `{"error": "expiry ... not in available list", "available_expiries": [...]}` |
| 策略不认识 | `{"error": "unknown strategy ...", "available_strategies": [...]}` |
| 腿定价失败 | `{"error": "could not price ..."}` |
