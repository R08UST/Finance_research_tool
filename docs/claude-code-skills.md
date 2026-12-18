# Claude Code / Agent Skills 接入

本仓库提供 **20 个自然语言自动触发的顶层 skill**（`skills/fin-*/SKILL.md`），在 Claude Code / Codex / Cursor / Gemini CLI / OpenCode 中说人话即可驱动投研取数、规则评估与数字验算。**分析由调用方 Agent 直接基于 CLI 返回的原始数据完成**，不需要项目侧的 `LLM_API_KEY`。

> 权威清单与路由表见 [`AGENTS.md`](../AGENTS.md)。本文件只做总体接入说明。

## 架构：data-layer skill

```
用户问 → Agent 决定调 skill → scripts/fin <subcommand> 取原始 JSON → Agent 基于数据写分析
```

- Python 端只跑**纯数据 / 纯规则**：`src/agent/tools/*` 的 quote / history / trend / chip / capital_flow / disclosure / sentiment / valuation / quality 等 handler，加上 `src/services/rules/*`（`bundle_service`、`watch_rules`）与零依赖 `rigor_tools`。**零 LLM 调用**。
- **判断与建议由 Agent 完成**：回复中的结论、关键位、风险提示由调用方 Agent 基于客观指标/规则引擎输出推导，不是项目侧另一个 LLM 的二手结论。
- **不需要配 `LLM_API_KEY`**：CLI 本身跑不了 LLM，自然不需要。
- 统一入口：`scripts/fin`（Git Bash / WSL / Linux / macOS）或 `scripts\fin.cmd`（Windows cmd/PowerShell），锁定 WSL `.venv/bin/python -m ai_cli`。

## 目录布局

```
skills/
├── fin-guide/                  # 极薄路由入口
├── fin-stock/                  # 行情 + 技术面 + 流动性
├── fin-portfolio/              # 持仓 + 浮盈 + 集中度 + 风险告警
├── fin-disclosure/             # A 股公告（巨潮）
├── fin-sentiment/              # A 股散户情绪代理
├── fin-earnings/               # 财报前瞻 / 复盘
├── fin-estimates/              # 卖方一致预期 + 评级修正
├── fin-valuation/              # DCF / 相对 / SOTP + 美股 SaaS 压缩
├── fin-funda/                  # 美股 SEC EDGAR filings
├── fin-options/                # 美股期权策略 payoff
├── fin-voice/                  # KOL / News / Crowd 三层声音
├── fin-market/                 # 大盘 + 板块涨跌复盘
├── fin-strategy/               # 11 个策略评估 + 只读回测摘要
├── fin-notebook/               # 财报 PDF → NotebookLM RAG
├── fin-verify/                 # 精确验算 + Benford + 报告数字审计
├── fin-quality/                # 7 条去劣硬指标 + A/B/C 置信分级
├── fin-bottleneck/             # 供应链瓶颈猎手（方法论，无 CLI）
├── fin-quick-screen/           # 巴菲特 6 闸门 10 分钟快筛（PASS/FAIL/GRAY）
├── fin-news-pulse/             # 单票异动 / 新闻脉冲归因
└── fin-thesis-guardian/        # 论文基线 + 假设 ID + 红线检查 + 漂移检测
tools/
├── validate_skills.py          # skill 树校验（frontmatter / 体积 / references）
├── package_skills.py           # 打包 dist/skills/*.zip
├── run_watch_rule.py           # YAML 规则引擎 CLI（0 静默 / 10 需复核 / 2 参数 / 1 失败）
├── research_index.py           # 规则 / 假设 / 报告索引（JSON 或 --brief）
├── watch_601689.sh             # 601689 每日盯盘（静默日确定性简报，不调 claude）
└── is_trading_day.py           # 交易日守卫
watchlist/
├── 601689_拓普集团.md          # 人工论文速览（权威源见 rules/）
├── rules/*.yaml                # 论文基线 + 假设 H1..Hn + 触发器 + 质量检查
└── reports/                    # 盯盘报告
ai_cli/
├── cli.py                      # 25 个子命令（业务 / NotebookLM / meta / bundle）
├── capabilities.py             # 离线能力发现元数据
└── tests/
src/services/
├── bundle_service.py           # 复合取数 profiles（snapshot/watch/screen/pulse/earnings/deep）
├── watch_rules.py              # 纯函数 YAML 规则引擎
└── history_loader.py           # 零未来函数历史加载
```

Skill 发现：若插件已安装，宿主 `Skill`/`activate_skill` 工具按 `name` 查找；若在仓库内开发但未安装插件，直接 `Read skills/<fin-name>/SKILL.md` 并按其「调用方式」运行 `scripts/fin`。本地同步可运行 `.venv/bin/python scripts/sync_host_skills.py`（生成到 `.claude/skills/` 或 `.agents/skills/`，不提交）。

## 直接使用 CLI

```bash
# 快照（quote + trend）
scripts/fin bundle --profile snapshot --codes 600519 --detail summary

# 规则盯盘（quote/history/trend/chip/disclosure/sentiment）
scripts/fin bundle --profile watch --codes 601689 --detail full
.venv/bin/python tools/run_watch_rule.py --rule "watchlist/rules/601689_拓普集团.yaml" --json

# 异动归因（含 benchmark）
scripts/fin bundle --profile pulse --codes 601689 --detail evidence

# 10 分钟快筛
scripts/fin bundle --profile screen --codes 600519 --detail evidence

# 报告数字审计
scripts/fin verify-data --mode audit-report --audit-action extract --report "watchlist/601689_拓普集团.md"
scripts/fin verify-data --mode audit-report --audit-action verdict --results @audited_results.json

# 离线自检
scripts/fin capabilities
scripts/fin describe stock-data
scripts/fin doctor --offline
```

## 输出契约

- **stdout**：单行 JSON（便于 `| jq`）；stderr 是日志（`LOG_LEVEL` 默认 `WARNING`）。
- **副作用**：不调 LLM，不发通知；网络取数只读行情/公告/财报等公开数据。
- **bundle 槽位契约**：`slot_meta[slot]` = `status`（`ok`/`missing`/`stale`/`failed`/`not_applicable`）+ `source`/`observed_at`/`fetched_at`/`retryable`/`recovery`；顶层 `sufficiency` = `level`（`complete`/`degraded`/`insufficient`）。缺数据就是缺数据：规则引擎标 `UNKNOWN`，公告关键词命中永远 `PENDING_VERIFY`，基金不适用 OHLCV 槽位统一 `not_applicable`。
- **退出码**：`0` 至少一个成功/静默；`1` 全部失败/运行失败；`2` 参数或规则错误；`3` 依赖或解释器缺失；`tools/run_watch_rule.py` 另用 `10` 表示 `needs_agent_review=true`。

## 测试与校验

```bash
# 全量离线测试（WSL .venv）
.venv/bin/python -m pytest ai_cli/tests tests/ -q

# skill 树校验（20 skills + 4 host manifests）
.venv/bin/python tools/validate_skills.py

# 报告审计离线 live
scripts/fin verify-data --mode audit-report --audit-action extract --report "watchlist/601689_拓普集团.md"
.venv/bin/python tools/research_index.py
```

## 排查

| 现象 | 排查方向 |
|---|---|
| Claude 不触发 skill | 检查宿主插件/同步后的 skill 目录；`description` 是否包含用户原话关键词 |
| stdout 不是合法 JSON | 查看 stderr 日志定位第三方库 `print()` |
| `exit 3 DEPENDENCY_MISSING` | 确认 WSL `.venv/bin/python` 存在并装有依赖；**不要**在 Windows 侧重装 venv |
| 某 slot `failed` / `UNKNOWN` | 数据源限流或未配置；在分析中明确告知数据缺失，不要硬编结论 |
| `run_watch_rule.py` 返回 10 | `needs_agent_review=true`，查看 `review_reasons` 后由 Agent 复核 |
| 静默日仍想看 LLM 复核 | `tools/watch_601689.sh --force-llm` |
