# Strategy YAML schema (rubric source)

Every strategy in `strategies/*.yaml` carries the same shape. The CLI returns
the parsed YAML under `strategy` plus the live data slots under `data`.

## Strategy block

| Field | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes | Stable id; matches the file stem |
| `display_name` | string | yes | Human-readable Chinese name |
| `description` | string | yes | One-liner |
| `category` | string | yes | `trend` / `range` / `breakout` / `pullback` / `momentum` / `reversal` / `sentiment` / `framework` |
| `core_rules` | int[] | no | Indices into `instructions` step list |
| `required_tools` | string[] | yes | Names of tools the rubric references |
| `aliases` | string[] | no | Alternative ids the CLI accepts |
| `default_active` | bool | no | Used by the project's strategy router; safe to ignore |
| `default_router` | bool | no | Same |
| `default_priority` | int | no | Same |
| `market_regimes` | string[] | no | `trending_up` / `trending_down` / `volatile` / `choppy` / `bottom` / `top` |
| `instructions` | string (multi-line) | yes | **The actual rubric**. This is what Claude applies to the data. |

## Data block (per code)

The CLI pulls the same slots the rubric typically references:

| Slot | Source | What rubric uses it for |
|---|---|---|
| `quote` | `_handle_get_realtime_quote` | Current price, change_pct, vol; entry/exit triggers |
| `history` | `_handle_get_daily_history` (default 60d) | High/low pivots, breakout levels |
| `trend` | `_handle_analyze_trend` | MA alignment, MA20 slope, MACD/RSI, support/resistance |
| `volume` | `_handle_get_volume_analysis` (≤ 30d) | Volume ratio, breakout confirmation, divergence |
| `pattern` | `_handle_analyze_pattern` | Reversal / continuation patterns |

Each slot is independently `{"error": "..."}` on failure — bundle still emits.

## Applying the rubric

Strategies typically read in this order:

1. **Setup gate** — does the regime match? (e.g. `bull_trend` requires MA5 ≥ MA10 ≥ MA20)
2. **Position rule** — where's price in the structure? (回踩 / 突破 / 中枢 / 形态)
3. **Confirmation** — volume / divergence / pattern sign-off
4. **Score adjustment** — lift or cut a base sentiment score per the YAML's `评分调整建议` table
5. **Output line** — "买入 / 观望 / 减仓" + stop level + 风险点

Claude should walk through these steps explicitly in the response so the user
sees which conditions hit and which didn't.

## Edge cases

- `chan_theory` / `wave_theory` (`category: framework`) carry no opinion until
  multi-level resonance is found — say so honestly when no clear signal.
- `dragon_head` requires a sector-leadership check that the data slots don't
  cover; flag the gap and recommend a sector ranking lookup (`market-data`).
- Open-end funds (codes like `519066`) have no OHLCV — `strategy-analyze` will
  return mostly errors. Use `analyze-stock` (which routes funds to NAV) instead.
