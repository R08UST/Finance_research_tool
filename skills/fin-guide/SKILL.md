---
name: fin-guide
description: 跨仓 / 无 AGENTS.md 时的极薄路由入口。当用户第一次问股票/ETF/基金行情、持仓、估值、财报、公告、情绪、期权、策略、回测、大盘复盘、SEC filings、NotebookLM 等投研任务但不确定该用哪个 skill 时调用；也负责引导用 `scripts/fin capabilities / describe / doctor --offline` 发现能力。**简单问价直接 `scripts/fin bundle --profile snapshot` 并立即停止，绝不把简单问价升级成深研**。不要用于已经明确指向某个 `fin-*` 原子 skill 的请求（直接调用对应 skill），不要用于非金融任务。
---

# fin-guide · 极薄路由入口

本 skill 只做两件事：**路由到正确的原子能力** + **阻止过度升级**。CLI 返回原始数据，分析由你（Claude）写；不需要 `LLM_API_KEY`。

## 何时调用（正反互斥）

**正向**：
- 用户第一次问股票 / ETF / 基金 / 持仓 / 估值 / 财报 / 公告 / 情绪 / 期权 / 策略 / 大盘 / SEC filings / NotebookLM，但**不确定该用哪个 skill**
- 需要发现 / 自检 CLI 能力：`scripts/fin capabilities` / `describe <subcommand>` / `doctor --offline`
- 跨仓或没有 `AGENTS.md` 路由表的场景

**不要**：
- 用户已经明确指向某个具体原子 skill（直接调用该 `fin-*` skill，不经过本路由）
- 非金融任务
- 简单问价时不要套完整投研流程：**直接 `bundle --profile snapshot` 即停**

## 铁律：先判断是否简单问价

用户只问「现在多少钱 / 涨了多少 / 走势怎样 / 能不能买」等**单点快照**时：

```bash
scripts/fin bundle --profile snapshot --codes <CODE> --detail summary
```

拿到 `quote` + `trend` 后直接回答，**然后立即停止**。不要自动追加 valuation / estimates / deep / `--intel` / notebook，除非用户明确要求深度研究。

## 路由表（先路由，再取数）

| 用户意图 | 首选 Skill | CLI / 下一步 |
|---|---|---|
| 个股 / ETF / 基金现价、走势、流动性 | `fin-stock` | `scripts/fin stock-data --codes ...`；简单问价用 `bundle --profile snapshot` |
| 每日盯盘 / 异动归因 | `fin-stock` + `bundle` | `bundle --profile watch` 或 `pulse` |
| 持仓盈亏、集中度、止损告警 | `fin-portfolio` | `scripts/fin portfolio-data` |
| 贵不贵、内在价值、DCF / SOTP | `fin-valuation` | `scripts/fin valuation-data --code ...`；美股 SaaS 走 `saas-valuation-data` |
| 财报前瞻 / 复盘 | `fin-earnings` | `scripts/fin earnings-data --code ...` |
| 卖方一致预期 / 评级修正 | `fin-estimates` | `scripts/fin estimate-data --code ...` |
| 公告、减持、订单、问询函 | `fin-disclosure` | `scripts/fin disclosure-data --code ...` |
| 美股 SEC 原始 filings | `fin-funda` | `scripts/fin funda-data --ticker ...` |
| 散户情绪 / KOL / 新闻声音 | `fin-sentiment` / `fin-voice` | `scripts/fin sentiment-data / voice-data` |
| 期权策略 payoff | `fin-options` | `scripts/fin options-data --ticker ... --strategy ...` |
| 大盘 / 板块复盘 | `fin-market` | `scripts/fin market-data --region cn\|us` |
| 指定策略评估 / 回测摘要 | `fin-strategy` | `scripts/fin strategy-analyze` / `backtest-data` |
| 排雷 / 公司质量初筛 | `fin-quality` | `scripts/fin quality-screen-data --codes ...` |
| 数字验算 / 多源交叉 / Benford | `fin-verify` | `scripts/fin verify-data --mode ...` |
| 产业链瓶颈 / 隐形冠军 | `fin-bottleneck` | 方法论 skill，无 CLI；追问「瓶颈消失时谁失去定价权」 |
| 台股月营收 / 台股行情 / 近 5 年财务 | `twstock-data`（CLI） | `scripts/fin twstock-data --code 2330 --action revenue\|quote\|financials\|all`；`--search 台積` |
| 产业链主题隐性集中 / 共享假设 | `fin-thesis-guardian` + `watchlist/themes/` | `tools/research_index.py` 看 `themes.shared_exposure` |
| 深度对抗研报 / 建仓前尽调 / 多空辩论 | `fin-deep-research` | `bundle --profile deep --detail full --out research_reports/<code_name>/bundle_<YYYYMMDD>.json`；三阶段反锚定 + Kill Criteria Hard Gate + `audit-report` FAIL 不准出 |
| A 股财报 PDF 深度 RAG | `fin-notebook` | `scripts/fin notebook-*`（首次需 `notebook-init`） |

## 互斥边界（不要越界）

- 简单问价 ≠ 深度研究：**不许**把 snapshot 升级成 `--profile deep` 或 `--intel`；完整深度对抗研报明确走 `fin-deep-research`。
- 台股月营收 / 行情 / 财务走 `twstock-data`（TWD）；台股不是 `stock-data` 的覆盖范围。
- 大盘/板块 → `fin-market`，不要用 `fin-stock` 分析指数。
- 公告列表 → `fin-disclosure`；同步 PDF 到 NotebookLM → `fin-notebook`。
- 期权 payoff 只算损益结构，不替代正股研究。
- 港股/美股不支持公告 / 散户情绪 / NotebookLM（仅 A 股）。
- `fin-verify` 只做单点 Decimal 验算，不做完整 DCF（→ `fin-valuation`）。
- 实盘脚本 / 盯盘规则不在这里改；本 skill 只负责路由。

## 能力发现与自检（离线可用）

```bash
scripts/fin capabilities                      # 列出全部子命令、市场、资产类型、成本、副作用、bundle profiles
scripts/fin capabilities --category data      # 按类别过滤：data/analysis/valuation/rigor/portfolio/notebook/meta
scripts/fin describe stock-data               # 精确参数 schema / 默认值 / 示例 / 常见错误恢复
scripts/fin doctor --offline                  # 检查 .venv、依赖、stock_analysis.db、.env 键名、skills/
```

统一执行器：`scripts/fin`（Git Bash / WSL / Linux / macOS）或 `scripts\fin.cmd`（Windows cmd / PowerShell）。不要绕过 `.venv/bin/python` 直接跑系统 `python`。

## 复合取数 profiles（单次调用共享缓存）

| profile | 槽位（摘要） | 用途 |
|---|---|---|
| `snapshot` | quote + trend | 快速看价（默认 `--detail summary`） |
| `watch` | quote + history(70d) + trend + chip + disclosure(30d) + sentiment | 每日盯盘 |
| `screen` | quote + quality_screen + valuation + disclosure(30d) | 快筛 |
| `pulse` | quote + history(65d) + trend + capital_flow + chip + disclosure(14d) + sentiment + voice + benchmark | 异动归因（含大盘基准去 β） |
| `earnings` | quote + earnings + estimates + disclosure(60d) A 股 / funda 美股 | 财报事件 |
| `deep` | quote + history(252d) + trend + quality_screen + valuation + estimates + earnings + disclosure/funda + sentiment/voice | 深研落盘（`--detail full --out file.json`） |

每个槽位带 `slot_meta`（`status` live: ok/missing/stale/failed/not_applicable、`source`、`observed_at`、`fetched_at`、`retryable`、`recovery`）与顶层 `sufficiency`（`complete` / `degraded` / `insufficient`）。

## 解读红线

- CLI 只给原始数据：不要在回复里粘贴 JSON，要写自己的判断。
- `{"error": ...}` 或 `status != ok` 是正常部分失败：如实说出缺什么，**不要把缺数据解读成没风险**。
- `kind=fund` 没有 OHLCV：不要对开放式基金套 MA/MACD/RSI。
- `signal_score` 是综合指标，不是方向预测。
- 关键数字（市值 / 估值 / 多源财务）先过 `fin-verify`；信息置信按 A/B/C 分级（A 数据充裕 / B 需推算 / C 信息稀缺，C 级不要勉强下否决结论）。
