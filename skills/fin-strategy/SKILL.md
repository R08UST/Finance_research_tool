---
name: fin-strategy
description: 策略评估 + 回测摘要 skill（合并 strategy-analysis 与只读 backtest）。用项目内置 11 个策略（缠论 / 多头趋势 / 箱体震荡 / 龙头股 / 一阳三阴 / 缩量回调 / 放量突破 / 均线金叉 / 底部放量 / 情绪周期 / 波浪理论）评估单只 A 股 / 港股 / 美股；或查询系统已有回测摘要（整体 / 按策略 / 按个股 / --list-strategies）。当用户说「用 chan_theory 看 600519 / 按 SEPA 这只能买吗 / 以箱体震荡策略评一下 510300 / 按缠论买卖点」或问「历史胜率 / 哪个策略最近表现好 / 我之前对某股的分析准不准 / 都有哪些策略」时调用。**不会触发新回测**；如需重新回测请走项目 BacktestService / api/v1/backtest。**不要**用于无指定策略的普通行情（→ fin-stock）或基本面估值（→ fin-valuation）。**不需要 LLM_API_KEY**。
---

# 策略评估 + 回测摘要 / Strategy & Backtest

**架构说明**：① `strategy-analyze` 把策略 YAML 的 `instructions`（rubric）与当前数据切片（quote/history/trend/volume/pattern）一起返回，**评估由 Claude 按 rubric 套数据做出**；② `backtest-data` 是**只读**摘要，读取 `BacktestService` 已算好的评估，**绝不触发新回测**。完整字段/rubric 见 [`references/rubric-fields.md`](references/rubric-fields.md) 与 [`references/output-schema.md`](references/output-schema.md)。

## 何时调用（正反互斥）

**正向**：
- 「用缠论看下 600519」/「按 SEPA 这只能买吗」/「以箱体震荡策略评一下 510300」/「这只符合龙头股标准吗」/「按多头趋势策略 AAPL 现在能进吗」
- 「项目里有哪些策略可选」→ `strategy-analyze --list-strategies` 或 `backtest-data --list-strategies`
- 「这套系统历史胜率怎么样」（overall）/「bull_trend 策略最近表现」（`--strategy`）/「我之前对 600519 的分析准不准」（`--stock`）

**不要**：
- 「现在能不能买」（无指定策略）→ `fin-stock`；简单问价走 `bundle --profile snapshot`
- 用户要「用 X 策略**重新回测** Y」→ 本 skill 不能触发新回测，告知去 `main.py --backtest` 或 web 端
- 估值 / 财务质量 / 公告 → `fin-valuation` / `fin-quality` / `fin-disclosure`

## 调用方式

```bash
# 列出 11 个内置策略（id / 中文名 / 类别）
scripts/fin strategy-analyze --list-strategies

# 用某策略评一只票（--strategy 接受 id、中文 display_name 或 alias）
scripts/fin strategy-analyze --code 600519 --strategy chan_theory
scripts/fin strategy-analyze --code AAPL --strategy bull_trend --days 120

# 回测摘要（三种模式互斥：--strategy / --stock / --list-strategies）
scripts/fin backtest-data
scripts/fin backtest-data --eval-window-days 60
scripts/fin backtest-data --strategy bull_trend
scripts/fin backtest-data --strategy chan_theory --eval-window-days 90
scripts/fin backtest-data --stock 600519
scripts/fin backtest-data --stock 600519 --limit 20
scripts/fin backtest-data --list-strategies
```

策略 id：`bull_trend`（默认多头趋势）/ `chan_theory`（缠论）/ `box_oscillation`（箱体震荡）/ `dragon_head`（龙头股）/ `one_yang_three_yin`（一阳三阴）/ `shrink_pullback`（缩量回调）/ `volume_breakout`（放量突破）/ `ma_golden_cross`（均线金叉）/ `bottom_volume`（底部放量）/ `emotion_cycle`（情绪周期）/ `wave_theory`（波浪理论）。

退出码：`0` 成功（含回测 info「没数据」）；`1` 数据完全失败 / 服务端 hard error；`2` 参数错误；`3` 依赖缺失。`data.*` 或 `result` 可能含 `{"error": ...}` / `{"info": ...}`，bundle 仍会返回。

## 你（Claude）的工作

### A. 策略评估（strategy-analyze）
1. **读 `strategy.instructions` 作为 rubric**，严格按它的步骤走，不要套 `fin-stock` 的通用模板。
2. **把 `data.*` 套到每一步**：要求判断 MA 排列 → `data.trend.ma_alignment`；看放量/缩量 → `data.volume.recent_avg_ratio` / `signal`；识别背驰 → `data.trend` 的 MACD + `data.history` 高低点；形态反转 → `data.pattern.patterns`。
3. **按 rubric 的评分调整建议 / 输出要求出结论**，明确说出当前不满足策略的哪几条。
4. 红线：❌ 忽略 `strategy.instructions`；❌ 在 error 字段硬编结论；❌ 把策略名当看多/看空（很多是中性框架）；❌ 在 `--list-strategies` 下臆测策略效果，只列元数据。

### B. 回测摘要（backtest-data，只读）
按 `mode` 读：
- **overall**：总评估次数 + 完成率（`completed_count / total_evaluations`）；核心三件套（`win_rate_pct` / `direction_accuracy_pct` / 平均收益）；风控真实性（`stop_loss_trigger_rate` / `take_profit_trigger_rate`）；`advice_breakdown` 看是否过度乐观。
- **strategy**：同上但对单一策略；重点对比单策略指标 vs overall 平均，看是否跑赢自身基准。
- **stock**：这只票的历史胜率；`recent_evaluations` 看最近 N 次 outcome（方向对错 / 止损触发）；提炼行情模式。
- **list-strategies**：简洁列出 11 个策略；用户问「哪些可选」可补各自适用场景。

红线：
- ❌ `result` 是 `{"info": ...}`（没跑过回测）时硬编「胜率 50% / 建议持有」——**直接说没跑过**，建议去 `main.py --backtest` 或 web 端
- ❌ 把回测胜率当未来胜率——历史不代表未来，**必须加免责**
- ❌ 在 strategy 模式假设策略名=表现好；某些策略可能 `supported: false` 暂无 skill 级统计
