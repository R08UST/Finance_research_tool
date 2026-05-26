---
name: strategy-analysis
description: 用项目里 11 个内置策略（缠论 / 多头趋势 / 箱体震荡 / 龙头股 / 一阳三阴 / 缩量回调 / 放量突破 / 均线金叉 / 底部放量 / 情绪周期 / 波浪理论）评估单只 A 股 / 港股 / 美股。用户说「用 chan_theory 看 600519」/「按 SEPA 标准这只能买吗」/「以箱体震荡策略评一下 510300」/「这只符合龙头股标准吗」/「按缠论买卖点位置」时调用。CLI 同时返回策略文本规则（rubric）+ 当前数据切片（trend/volume/pattern/history），由 Claude 把规则套到数据上做评估。**不会**触发新回测；如需历史胜率请用 backtest skill。**不需要 LLM_API_KEY**。
---

# 策略分析 / Strategy Analysis

**架构说明**：本 skill 是**方法论 skill**——CLI 把策略 YAML 里的 `instructions` 文本（rubric）和当前数据一起返回，**评估由你（Claude）按 rubric 套到数据上做出**。区别于 `backtest`（读历史胜率）和 `analyze-stock`（不带特定方法论的全数据 bundle）。

## 何时调用

**正向**：
- 「用缠论看下 600519」/「按 SEPA 这只能买吗」
- 「以箱体震荡策略评一下 510300」
- 「这只符合龙头股标准吗」/「按多头趋势策略 AAPL 现在能进吗」
- 「项目里有哪些策略可选」（→ `--list-strategies`）

**不要**：
- 「这套策略历史胜率」→ `backtest`
- 「现在能不能买」（无指定策略）→ `analyze-stock`
- 「重新跑一遍 X 策略的回测」→ 不能，告诉用户去 `main.py --backtest`

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 列出 11 个内置策略
$PY -m ai_cli strategy-analyze --list-strategies

# 用某策略评一只票
$PY -m ai_cli strategy-analyze --code 600519 --strategy chan_theory
$PY -m ai_cli strategy-analyze --code AAPL --strategy bull_trend --days 120
```

策略 id 列表（`strategies/*.yaml` 文件名）：

| id | 中文 | 类型 |
|---|---|---|
| `bull_trend` | 默认多头趋势 | trend |
| `chan_theory` | 缠论 | framework |
| `box_oscillation` | 箱体震荡 | range |
| `dragon_head` | 龙头股 | momentum |
| `one_yang_three_yin` | 一阳三阴 | reversal |
| `shrink_pullback` | 缩量回调 | pullback |
| `volume_breakout` | 放量突破 | breakout |
| `ma_golden_cross` | 均线金叉 | trend |
| `bottom_volume` | 底部放量 | reversal |
| `emotion_cycle` | 情绪周期 | sentiment |
| `wave_theory` | 波浪理论 | framework |

`--strategy` 接受 id（`chan_theory`）、display name（`缠论`）或 yaml 里的 alias 之一。

## 退出码

- `0` 成功
- `1` 数据完全失败（quote/history/trend 全 error）
- `2` 参数错误
- `3` 项目依赖缺失

## 输出

stdout 单行 JSON：

```json
{
  "ok": true,
  "command": "strategy-analyze",
  "code": "600519",
  "strategy": {
    "id": "chan_theory",
    "display_name": "缠论",
    "description": "...",
    "category": "framework",
    "required_tools": ["get_daily_history", "analyze_trend", "get_realtime_quote"],
    "aliases": ["缠论", "缠论分析"],
    "instructions": "**缠论（Chan Theory）**\n核心框架：分型 → 笔 → 线段 → 中枢 → 趋势\n## 分析步骤\n..."
  },
  "data": {
    "quote": { ... },
    "history": { ... },
    "trend": { ... },
    "volume": { ... },
    "pattern": { ... }
  }
}
```

每个 `data.*` slot 都可能是 `{"error": "..."}`，仍然返回整个 bundle。

## 你（Claude）的工作

1. **读 `strategy.instructions` 作为 rubric**——这是策略原文，**严格按它的步骤走**。
2. **把 `data.*` slot 套到 rubric 的每一步上**：
   - rubric 说"判断 MA 排列"→ 看 `data.trend.ma_alignment`
   - rubric 说"看放量/缩量"→ 看 `data.volume.recent_avg_ratio` / `data.volume.signal`
   - rubric 说"识别背驰"→ 看 `data.trend` 里 MACD 字段配合 `data.history` 的高低点
   - rubric 说"形态/反转"→ 看 `data.pattern.patterns`
3. **按 rubric 的"评分调整建议" / "输出要求"出结论**，不要套 `analyze-stock` 的通用模板。
4. **明确说出当前不满足策略的哪几条**——用户拿这个结论决定执不执行该策略。

### 红线

- ❌ 忽略 `strategy.instructions`，套通用技术分析回答
- ❌ 看到 `error` 字段硬编结论
- ❌ 把策略名 = 看多 / 看空（很多策略是中性框架）
- ❌ 在 `--list-strategies` 模式下臆测策略效果——只列出元数据
