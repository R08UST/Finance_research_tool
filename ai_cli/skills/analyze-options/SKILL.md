---
name: analyze-options
description: 美股期权策略 payoff 到期日计算。支持 8 种策略：covered_call / cash_secured_put / vertical_call / vertical_put / straddle / strangle / collar / iron_condor。当用户问「AAPL 200 covered call 收益率 / NVDA 800-900 vertical call payoff / SPY straddle break-even / iron_condor 区间在哪」时调用。CLI 走 yfinance 拉期权链，按用户指定的 strike + expiry 取 leg，用 mid 价计算 payoff_curve + break_even + max_profit/max_loss + liquidity_warning。**仅美股**（A 股期权数据稀疏，暂不支持）。**不算 Greeks**，只算到期日终值。**不需要 LLM_API_KEY**。
---

# 期权 payoff / Options

**架构说明**：本 skill 是**方法论 skill**——CLI 拉期权链 + 算 payoff 数学 + 给 rubric，**结论由 Claude 写**。注意是**到期日 payoff**（terminal value），不是路径 / Greeks，也不做参数优化。

## 何时调用

**正向**：
- 「AAPL 200 covered call 年化收益多少」
- 「NVDA 800 / 900 bull call spread 风险收益」
- 「SPY straddle 押 FOMC，break-even 在哪」
- 「iron condor 区间策略，QQQ 应该选哪几个 strike」
- 「我持有 AAPL 想 collar 对冲，K_put 190 / K_call 210」

**不要**：
- 「这个 strike 合理吗 / 应该选哪个 strike」→ 本 skill 不做参数搜索 / 优化，由 Claude 拿到 payoff 后自己判
- 「Greeks 是多少」→ 本 skill 不算 Greeks（payoff_curve 是 terminal value，不是路径）
- A 股 / 港股期权 → **不支持**，akshare 数据稀疏
- 「期权链都有哪些 strike」→ 本 skill 设计是"给定 strategy + strike → 算 payoff"，列链非主用例

## 调用模式 ⚠️ 中-高体积输出

**本 skill 单次输出 5-15 KB**（41 个 payoff 点 × 多 leg + yfinance row 字段）。按下表选模式：

| 场景 | 模式 |
|---|---|
| 单策略 + 单组 strike，用户问"算一下" | **主 context 直接调**（默认） |
| 批量比对 ≥ 3 组 strike / 多个 expiry | **subagent 调用** |
| 多策略对比（同 ticker 同时跑 covered_call / vertical / collar） | **subagent 调用** |
| 主 context 已经叠了多个 skill 输出 | **subagent 调用** |

**subagent 调用模板**：

```
description: "Options payoff for <TICKER> <STRATEGY>"
prompt: "
跑 `python -m ai_cli options-data --ticker <T> --strategy <S> --strike <K> --expiry <E>`。
读 stdout JSON 后用 ≤600 字（中文）报告：

1. 标的与策略：underlying_price / strategy / expiry / 各腿 strike + mid premium
2. 关键指标：break_even（列出所有）/ max_profit / max_loss（None 标记 'unlimited'）
3. payoff 形状描述：覆盖 underlying ±X% 区间内的 P&L 走势（线性 / 截断 / V 形 / 区间盒子），并给出在 underlying_price 的 P&L
4. 流动性：warnings 字段原文；如果 leg openInterest < 50 或 volume < 50 标红
5. 给一句策略适用观点判断（横盘 / 缓涨 / 押爆走 / 已持股对冲）
不要返回原始 payoff_curve 数组，只描述形状。
"
```

主 Claude 拿总结后接年化收益计算（CLI 不算 annualized，用 max_profit / DTE 自己算）和策略对比。

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# Covered call
$PY -m ai_cli options-data --ticker AAPL --strategy covered_call --strike 200 --expiry 2026-06-21

# Vertical call spread
$PY -m ai_cli options-data --ticker NVDA --strategy vertical_call --strike-long 800 --strike-short 900 --expiry 2026-06-21

# Straddle
$PY -m ai_cli options-data --ticker SPY --strategy straddle --strike 580 --expiry 2026-06-21

# Iron condor (4 strikes ascending: K_short_put, K_long_put, K_long_call, K_short_call)
$PY -m ai_cli options-data --ticker QQQ --strategy iron_condor --strikes 480,490,540,550 --expiry 2026-06-21
```

省略 `--expiry` 用最近一个可用到期日。

## 退出码

- `0` 成功
- `1` handler 报错（无期权链 / 找不到 strike / 定价失败）
- `2` 参数错误
- `3` 依赖缺失（yfinance）

## 输出

详细 schema 见 [references/options-schema.md](references/options-schema.md)。简要：

```json
{
  "ok": true,
  "command": "options-data",
  "result": {
    "ticker": "AAPL",
    "strategy": "covered_call",
    "expiry": "2026-06-21",
    "underlying_price": 195.5,
    "params": {"strike": 200, "premium": 4.6},
    "payoff_curve": [
      {"underlying": 175.0, "pnl": -15.9},
      ...,
      {"underlying": 215.0, "pnl": 9.1}
    ],
    "break_even": [190.9],
    "max_profit": 9.1,
    "max_loss_at_zero": -190.9,
    "legs": {"short_call": {...}},
    "warnings": [],
    "rubric": "covered call 策略要点：① 收 premium 作为收益增厚 ..."
  }
}
```

## 你（Claude）的工作

1. **看 payoff_curve 整体形状**：
   - 利润上限有没有 cap（max_profit = null 表无限）
   - 损失下限（max_loss = null 表无限下行，常见 covered call / 卖期权）
2. **break_even 是关键判断点**：
   - 单 break_even：方向性策略（covered call / spread）
   - 双 break_even：波动率策略（straddle / strangle / iron condor）
3. **看 warnings**：
   - `low liquidity: openInterest=X, volume=Y` → 不要按 mid 价当成可执行价；实际成交可能滑点很大
4. **年化收益**：CLI 不算（需要 DTE 和 cash 投入），Claude 自己算：
   - `covered call`: max_profit / underlying × 365 / DTE
   - `cash_secured_put`: premium / strike × 365 / DTE
5. **策略选择**对应市场观点：
   - 横盘 / 微涨：covered call / iron_condor
   - 缓涨：vertical_call
   - 缓跌：vertical_put
   - 押爆走方向不明：straddle / strangle
   - 低价吸筹：cash_secured_put
   - 已持股对冲：collar

### 红线

- ❌ **mid 价 ≠ 可执行价**——低流动性时实际成本会高很多
- ❌ Payoff_curve 是**到期日终值**，不反映持仓期内的 mark-to-market 波动
- ❌ 不要把 max_loss 当成"最坏情况"——max_loss_at_zero 才是真正的极端
- ❌ A 股 / 港股期权别套这个 skill —— 数据源不覆盖
- ❌ Iron condor / strangle 看似低风险，**赢小亏大**，回撤需要严格止损
- ❌ 不要用本 skill 找"最优 strike"——它不做参数搜索；Claude 拿到 payoff 后自己判断
