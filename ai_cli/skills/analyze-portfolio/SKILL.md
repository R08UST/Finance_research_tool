---
name: analyze-portfolio
description: 分析用户当前持仓 + 风险快照。当用户询问我的持仓 / 浮盈浮亏 / 仓位风险 / 集中度 / 离止损还多远 / 最大回撤 / 我账户现在怎么样时调用。CLI 拉项目 PortfolioService 的真实持仓快照（账户聚合 / FIFO 或 平均成本 / 多账户聚合），由调用方（Claude）写解读，**不需要 LLM_API_KEY**。**仅在用户已经在项目里录入持仓时有数据**；未录入时返回空快照。
---

# 持仓 + 风险分析

**架构说明**：本 skill 拉取项目侧 `PortfolioService` 计算好的持仓快照与风险报告（含集中度 / 回撤 / 止损告警）。**所有数据已经算好**，你的任务是解读和呈现。

## 何时调用

**正向**：
- 「我现在持仓怎么样」
- 「浮盈多少」/「我账户里这只赚了多少」
- 「我现在仓位集中度高不高」
- 「最大回撤多少」/「离止损还差多远」
- 「我账户里最重的几只」

**不要**：
- 用户问的是某只他没买的股票 → `analyze-stock`
- 用户问大盘 → `market-review`

## 调用方式

```bash
python -m ai_cli portfolio-data                              # 默认（fifo + 含风险）
python -m ai_cli portfolio-data --account-id 1               # 指定账户
python -m ai_cli portfolio-data --include-positions          # 含完整持仓明细
python -m ai_cli portfolio-data --cost-method avg            # 平均成本
python -m ai_cli portfolio-data --no-risk                    # 跳过风险报告
python -m ai_cli portfolio-data --as-of 2026-04-20           # 指定快照日期
```

预计耗时 1–3 秒（数据来自本地 SQLite）。

## 退出码

- `0` 拿到快照（即使账户为空也是 0，只要 status=ok）
- `1` snapshot status=failed / not_supported
- `2` 参数错误
- `3` 项目依赖缺失

## 输出

stdout 单行 JSON：`{ok, command, as_of, snapshot, risk, errors}`。

完整 schema 见 [`references/snapshot-schema.md`](references/snapshot-schema.md)。

## 你（Claude）的工作

1. **总览一句话**：账户数 / 总权益 / 浮盈占总成本比例
2. **盈亏拆分**：`realized_pnl`（已实现）vs `unrealized_pnl`（浮动）
3. **集中度告警**：`risk.concentration.alert` 是否触发？最大单仓权重多少？过高需提醒分散
4. **回撤现状**：`risk.drawdown.max_drawdown_pct`（历史最大）vs `current_drawdown_pct`（当前）
5. **止损监控**：`risk.stop_loss.triggered_count` / `near_count` —— 触发的要立刻提醒，接近的列出
6. **持仓画像**（仅 `--include-positions` 时）：行业集中度 / 风格 / A·港·美仓位分布

## 不要做

- ❌ 当 `account_count == 0` 时假装在分析（直接告诉用户没有持仓数据）
- ❌ 直接转 JSON
- ❌ 把告警阈值（`risk.thresholds`）当结论 — 那是阈值，不是当前状态
