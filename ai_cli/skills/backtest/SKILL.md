---
name: backtest
description: 查看本仓库的策略回测摘要。当用户询问历史胜率 / 用 X 策略测下 / 哪个策略最近表现好 / 这只股票之前的分析准不准 / 系统整体回测指标 / 都有哪些策略时调用。CLI 三种模式：整体 / 按策略 / 按个股，外加 --list-strategies 列出 11 个内置策略。**只读取已有评估，不会触发新回测**；项目还没跑过回测时返回 info 提示，要老实告诉用户。**不需要 LLM_API_KEY**。
---

# 策略 / 个股回测

**架构说明**：本 skill 是**只读**的。回测引擎是项目侧的 `BacktestService`，本 skill 只读取它已经算好的评估摘要。**不会触发新的回测计算**（那需要走 `api/v1/backtest` 或 `main.py`）。

## 何时调用

**正向**：
- 「这套系统历史胜率怎么样」（→ overall）
- 「bull_trend 策略最近表现」/「箱体震荡策略胜率」（→ `--strategy`）
- 「我之前对 600519 的分析准不准」（→ `--stock`）
- 「项目里都有哪些策略」（→ `--list-strategies`）

**不要**：
- 用户问"用 X 策略**重新回测一下** Y" — 本 skill 不能触发新回测，告诉用户去用 `main.py --backtest` 或 web 端
- 用户问个股**当前**信号 → `analyze-stock`

## 调用方式

```bash
# 1. 整体回测摘要
python -m ai_cli backtest-data
python -m ai_cli backtest-data --eval-window-days 60     # 不同评估窗口

# 2. 按策略
python -m ai_cli backtest-data --strategy bull_trend
python -m ai_cli backtest-data --strategy chan_theory --eval-window-days 90

# 3. 按个股
python -m ai_cli backtest-data --stock 600519
python -m ai_cli backtest-data --stock 600519 --limit 20    # 取最近 N 条评估

# 4. 列出所有可用策略 id
python -m ai_cli backtest-data --list-strategies
```

`--strategy` / `--stock` / `--list-strategies` **互斥**。

预计耗时 1–3 秒（仅读 SQLite）。

## 退出码

- `0` 任何模式成功（含「没数据」的 info 响应）
- `1` 服务端 hard error
- `2` 参数错误
- `3` 项目依赖缺失

## 输出

stdout 单行 JSON。每种 mode 字段集不同；完整 schema + 11 个策略速查表见 [`references/output-schema.md`](references/output-schema.md)。

`result` 可能是 `{"info": "..."}` 表示未跑过回测——`ok` 仍为 `true`。

## 你（Claude）的工作

按 mode 不同：

### overall
1. 总评估次数 + 完成率（`completed_count / total_evaluations`）
2. 核心三件套：胜率（`win_rate_pct`）/ 方向准确度（`direction_accuracy_pct`）/ 平均收益
3. 风控真实性：止损触发率（`stop_loss_trigger_rate`）/ 止盈触发率（`take_profit_trigger_rate`）
4. 建议分布（`advice_breakdown`）—— 系统是不是过度乐观？

### strategy
- 同上但对单一策略
- 重点对比：单策略指标 vs overall 平均，**看是否跑赢自身基准**

### stock
1. 这只股票的历史胜率
2. `recent_evaluations` 看最近 N 次的 outcome：哪些方向对了、哪些止损触发
3. 提炼模式：是不是某种行情下系统对这只票就是不敏感

### list-strategies
- 把 11 个策略简洁列出来
- 用户暧昧（"哪些可选"）时可以加几句各自适用场景

## 不要做

- ❌ 当 `info: no data` 时硬编"胜率 50%"或"暂时没结果建议持有" — **直接说没跑过回测**，建议用户去运行 `main.py --backtest` 或 web 端
- ❌ 把回测胜率当成"未来胜率" — 历史不代表未来，**必须加这条免责**
- ❌ 在 strategy 模式下假设策略名 = 策略表现好；某些策略可能 `supported: false` 暂未实现 skill 级统计
