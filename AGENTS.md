# AGENTS.md

Guidance for AI coding agents (Claude Code, OpenAI Codex CLI, Cursor, OpenCode, Gemini CLI) working **inside this repo**. For end-user install / plugin distribution, see `README.md`.

## 情景导引路由表（先路由，再取数）

| 投资意图 | 首选 Skill | 停止条件 / 下一步衔接 |
|---|---|---|
| 简单问价 / 快照（现价、涨跌、走势） | `fin-guide` → `bundle --profile snapshot` | 拿到 quote + trend 即停，**绝不升级成深研** |
| 个股 / ETF / 基金走势、流动性、相关性 | `fin-stock` | 只问快照即停；需估值/财报再进 `fin-valuation` / `fin-earnings` |
| 10 分钟快筛 / 去劣初筛 / 巴菲特 6 闸门 | `fin-quick-screen` → `bundle --profile screen --detail evidence` | 闸门 1 能力圈必须反问投资者；数据稀缺 C 级标 `GRAY`，绝不误杀隐形冠军；输出 PASS/FAIL/GRAY + A/B/C |
| 每日盯盘 / 假设复核 / 论文基线 / 漂移检测 | `fin-thesis-guardian` + `bundle --profile watch` / `run_watch_rule.py` | 缺数据 `UNKNOWN`、公告命中 `PENDING_VERIFY`；静默日直接确定性简报，不调 LLM；漂移标红需人工确认 |
| 单票异动 / 新闻脉冲归因 | `fin-news-pulse` → `bundle --profile pulse --detail evidence` | 单 Agent 一次取数；先 z-score（60d 波动）与 benchmark 去 β，保留事件时间线；四分类，基本面/混合事件转 `fin-thesis-guardian` |
| 持仓盈亏、集中度、止损告警 | `fin-portfolio` | 风险告警后再按需补 `fin-disclosure` / `fin-valuation` |
| 贵不贵、内在价值、SOTP / DCF / 美股 SaaS 压缩 | `fin-valuation` | 承重数字必须过 `fin-verify`，验算后停 |
| 财报前瞻 / 财报后复盘 | `fin-earnings` | 看预期差再接 `fin-estimates` |
| 卖方一致预期 / 评级修正 | `fin-estimates` | 与 `fin-earnings` / `fin-valuation` 交叉 |
| 公告、减持、订单、问询函 | `fin-disclosure` | 关键词命中只标待核查，核实公告正文后再决定 |
| 散户情绪 / KOL / 新闻声音 | `fin-sentiment` / `fin-voice` | 仅作情绪层证据，不单独构成买入结论 |
| 美股 SEC 原始 filings | `fin-funda` | 拿文件列表/链接即停，不臆造原文内容 |
| 期权策略 payoff | `fin-options` | 只算损益结构，不替代正股研究 |
| 大盘 / 板块涨跌复盘 | `fin-market` | 作为背景归因；个股细节转 `fin-stock` |
| 技术策略评估 / 历史回测摘要 | `fin-strategy` | 回测只读；新回测走 `BacktestService` / `api/v1/backtest` |
| 排雷 / 公司质量初筛 | `fin-quality` | 数据稀缺标 C 级灰色，宁可漏网不可误杀 |
| 数字验算 / 多源交叉 / Benford | `fin-verify` | 通过/标差异/回原始财报后再下结论 |
| 产业链瓶颈 / 隐形冠军 | `fin-bottleneck` | 方法论 skill，无 CLI；从物理咽喉反推 Layer 2/3；追问「瓶颈消失时谁失去定价权」 |
| 台股月营收 / 台股行情 / 近 5 年财务 | `twstock-data` | 台股 4 位代码，币种 TWD；每月约 10 日前披露上月营收，AI 硬件主题领先指标 |
| 产业链主题隐性集中 / 共享假设 | `watchlist/themes/` + `tools/research_index.py` | 看 `themes.shared_exposure`（如 002050+601689 同押 `robot_actuator`） |
| 深度对抗研报 / 建仓前尽调 / 多空辩论 | `fin-deep-research` → `bundle --profile deep --detail full --out research_reports/<code_name>/bundle_<YYYYMMDD>.json` | 单次取数共享 bundle；三阶段反锚定；Kill Criteria Hard Gate；末尾分歧表；报告数字 audit-report `FAIL` 不准出 |
| 财报 PDF 深度 RAG | `fin-notebook` | 仅 A 股；首次需 `notebook-init` 登录 |

## What this repo is

A **data-layer** agent toolkit for A-share / HK / US equities, ETFs, open-end funds, portfolios, and backtests. The Python CLI under `ai_cli/` returns raw market data as JSON; the calling agent does all reasoning. **No `LLM_API_KEY` is required on this side** — you, the agent, are the analyst.

**当前 21 个顶层 Skill** 位于 `skills/fin-*/SKILL.md`（1 个路由 `fin-guide` + 20 个原子/编排 `fin-*`）；**26 个 CLI 子命令** 位于 `ai_cli/cli.py`（22 个业务/NotebookLM + 4 个 meta/bundle）。Skill 与 CLI 是多对多映射，数量不要互相混用。

## Skill discovery — important

The skills under `skills/` are **top-level plugin-distributed assets** (all prefixed `fin-`). Concretely:

- If the user has installed this repo as a plugin in their agent host, their host's `Skill` / `activate_skill` tool can find them by `name` — use that path.
- If you are working in this repo **without the plugin installed** (typical when developing the repo itself), the `Skill` tool will return `Unknown skill: <name>`. Do not give up — fall back to the manual workflow:

  1. `Read` the SKILL.md at `skills/<fin-name>/SKILL.md`
  2. Follow its "调用方式" / "Usage" section to run `scripts/fin` / `scripts\fin.cmd`
  3. Produce analysis per its "你（Claude）的工作" / "Your job" section

  This is functionally equivalent to invoking the skill — SKILL.md *is* the skill's prompt.
- For local host discovery without plugin install, run `python scripts/sync_host_skills.py` to mirror `skills/fin-*` into `.claude/skills/` (or `--host agents` → `.agents/skills/`). Synced dirs are not committed. `--check` detects drift; `--force` overwrites edited targets.
- Validate the skill tree with `python tools/validate_skills.py`; package zips into `dist/skills/` with `python tools/package_skills.py`.

## Runtime & canonical CLI invocation

**The env works. Do NOT rebuild it, do NOT create your own venv, do NOT fall back to a bare `python3` / `python`.** The one and only interpreter is the WSL-built uv-managed `.venv/bin/python` (CPython 3.11.15 + pandas + akshare).

Use the unified executors — they lock `.venv/bin/python` and avoid `bash -lc` re-parsing / stdout pollution:

- **Windows PowerShell / cmd.exe**: `scripts\fin.cmd <subcommand> [args...]`
- **Git Bash / WSL / Linux / macOS**: `scripts/fin <subcommand> [args...]`

```bat
scripts\fin.cmd stock-data --codes 600519 --no-news
scripts\fin.cmd verify-data --mode cross-validate --field revenue --values @values.json
scripts\fin.cmd bundle --profile snapshot --codes 600519 --detail summary
```

```bash
scripts/fin stock-data --codes 600519 --no-news
echo '{"年报": 7518, "Yahoo": 7500}' | scripts/fin verify-data --mode cross-validate --field revenue --values -
scripts/fin bundle --profile watch --codes 600519 --detail evidence --out out/600519.json
```

- `scripts/fin` detects Git Bash/MSYS and forwards `wsl.exe --cd <repo> -e .venv/bin/python -m ai_cli "$@"`; native WSL/Linux/macOS execs `$REPO_ROOT/.venv/bin/python -m ai_cli`. Missing venv → stderr + exit 3, **no system python fallback**.
- `scripts/fin.cmd` calls `wsl.exe --cd <repo> -e .venv/bin/python -m ai_cli %*` directly and propagates `%ERRORLEVEL%`.
- **JSON 参数**（`--values` 等）统一支持：字面量 JSON、`@file.json`（UTF-8 文件）、`-`（stdin）。
- **Windows 红线**：严禁在 Windows 侧重建 venv / 执行 `uv sync`，也不要在错误提示里建议重建（WSL 里的 `.venv` 会被破坏）。只有先确认 `.venv/bin/python -c "import pandas, akshare"` 真的失败后，才由维护者在 **WSL 内**用 `uv sync --extra data-cn`（或 `data-all`）修复。
- Output is single-line JSON to stdout; logs to stderr. Exit codes: `0` = at least one success, `1` = all failed, `2` = bad args (including bad JSON / missing `@file` / unknown `describe` subcommand), `3` = missing deps / missing interpreter.

## 能力发现与自检（离线）

```bash
scripts/fin capabilities                      # 全部子命令能力（category / markets / asset_kinds / cost / side_effects / network_required / common_errors）+ bundle profiles
scripts/fin capabilities --category data      # 按类别过滤：data/analysis/valuation/rigor/portfolio/notebook/meta
scripts/fin describe stock-data               # 子命令精确参数 schema / 默认值 / 示例 / 市场 / 副作用 / 恢复提示
scripts/fin doctor --offline                  # 检查 .venv/bin/python、依赖、data/stock_analysis.db、.env 键名（绝不输出值）、skills/
```

- `capabilities` / `describe` / `doctor --offline` 均离线可用，不访问网络。
- `describe <unknown>` → stderr 报错 + JSON error + **exit 2**。
- `doctor` 只列出 `.env` 的**键名**，永远不泄露 secret 值。

## 复合取数 `bundle`（Phase 1b）

```bash
scripts/fin bundle --profile <snapshot|watch|screen|pulse|earnings|deep> \
  --codes <csv> [--detail summary|evidence|full] [--days N] [--out path.json]
```

| profile | 槽位（摘要） | 用途 |
|---|---|---|
| `snapshot` | quote + trend | 快速看价（内部只拉一次 60d 历史） |
| `watch` | quote + 70d history + trend + chip + 30d disclosure + sentiment | 每日盯盘 |
| `screen` | quote + quality_screen + valuation + 30d disclosure | 快筛 |
| `pulse` | quote + 65d history + trend + capital_flow + chip + 14d disclosure + sentiment + voice + benchmark | 异动归因（含大盘基准去 β） |
| `earnings` | quote + earnings + estimates + 60d disclosure（A 股）/ funda（美股） | 财报事件 |
| `deep` | quote + 252d history + trend + quality_screen + valuation + estimates + earnings + disclosure/funda + sentiment/voice | 深研落盘 |

- **单次调用共享缓存**：同一 `(code, slot_key)` 只抓一次；history 按最长窗口单次拉取，trend 复用同一 DataFrame；voice 内部 sentiment/news 复用顶层缓存。
- **槽位契约**：每个 slot 有 `slot_meta[slot]` = `status`（`ok` / `missing` / `stale` / `failed` / `not_applicable`）、`source`、`observed_at`、`fetched_at`、`retryable`、`recovery`；顶层 `sufficiency` = `level`（`complete` / `degraded` / `insufficient`）、`missing_critical`、`missing_optional`。
- **`--detail`**：`full` = 原始槽位 + 完整 meta + sufficiency；`evidence` = 核心指标 + 精简 source/time/status；`summary` = 紧凑摘要（history 保留最近 5 个收盘 + 统计）。`--out` **始终**把 `full` bundle JSON 写盘，stdout 仍按 `--detail` 输出单行 JSON。
- 基金（`kind=fund`）不适用 OHLCV / 技术面 / 财务槽位，统一标 `not_applicable`。

## Skill inventory（21 skills，顶层 `skills/`）

| Skill | One-liner | CLI |
|---|---|---|
| `fin-guide` | 极薄路由入口；简单问价走 `bundle --profile snapshot` 即停 | `bundle` / `capabilities` / `describe` / `doctor` |
| `fin-stock` | A 股 / 港股 / 美股 个股 / ETF / 开放式基金 行情 + 技术面 + 流动性 + 可选相关性 | `stock-data --codes ...` |
| `fin-portfolio` | 用户当前持仓快照 + 浮盈 + 集中度 + 风险告警（需先录入 STOCK_LIST / STOCK_HOLDINGS） | `portfolio-data` |
| `fin-disclosure` | A 股个股近期公告（财报 / 减持 / 定增 / 问询函等，巨潮披露） | `disclosure-data --code ...` |
| `fin-sentiment` | A 股散户情绪代理（东财热度 / 雪球粉丝 / 百度投票） | `sentiment-data --code ...` |
| `fin-earnings` | 财报前瞻 / 复盘（按距下次 / 上次财报日自动切换 preview / recap） | `earnings-data --code ...` |
| `fin-estimates` | 卖方一致预期 + 评级修正趋势（A 股 akshare / 美港 yfinance） | `estimate-data --code ...` |
| `fin-valuation` | 通用三套估值（DCF 两段 + 相对 + SOTP）+ 美股 SaaS 估值压缩（EV/ARR + Rule of 40 + peer 百分位） | `valuation-data --code ...` / `saas-valuation-data --ticker ...` |
| `fin-funda` | 美股个股 SEC EDGAR filings 列表（10-K / 10-Q / 8-K / DEF 14A） | `funda-data --ticker ...` |
| `fin-options` | 美股期权策略 payoff（covered_call / vertical / straddle / iron_condor 等 8 种） | `options-data --ticker ... --strategy ...` |
| `fin-voice` | KOL / News / Crowd 三层声音交叉（依赖 `data/kol/digest/`） | `voice-data --ticker ...` |
| `fin-market` | 大盘 + 板块涨跌复盘（cn / us） | `market-data` |
| `fin-strategy` | 内置 11 个策略评估单只标的 + 只读回测摘要（整体 / 按策略 / 按个股） | `strategy-analyze --code ... --strategy ...` / `backtest-data ...` |
| `fin-notebook` | 把财报 PDF 推到 Google NotebookLM 做 RAG 深度研究（需 `notebook-init` 登录） | `notebook-sync --codes ...` 等 |
| `fin-verify` | 精确十进制验算 + Benford 造假检测（市值 / 估值 / 多源交叉 / 三情景 / 终值三维翻转）+ 报告数字审计闸门（承重 100% + 一般 15%，PASS/REVIEW/FAIL），零依赖 | `verify-data --mode ...` / `--mode audit-report --audit-action extract\|verdict` / `--mode terminal-value` |
| `fin-quality` | 7 条去劣硬指标筛掉「非一流」公司 + A/B/C 数据置信分级（宁可漏网不可误杀） | `quality-screen-data --codes ...` |
| `fin-bottleneck` | 供应链瓶颈猎手方法论（无 CLI）——从物理咽喉反向找 Layer 2/3 隐形冠军 | —（方法论 skill） |
| `fin-quick-screen` | 10 分钟巴菲特 6 道闸门快筛（PASS/FAIL/GRAY + A/B/C）；闸门 1 能力圈反问投资者，C 级数据缺口不误杀 | `bundle --profile screen --codes <csv> --detail evidence` |
| `fin-news-pulse` | 单票异动 / 新闻脉冲归因：单 Agent 一次 `pulse`，z-score（60d 波动）+ benchmark 去 β + 事件时间线 + 四分类 | `bundle --profile pulse --codes <code> --detail evidence` |
| `fin-thesis-guardian` | 投资论文守护：建基线 v1 + 假设 ID / 事件与季度红线检查 / 论文漂移检测（删红线/延期/放宽阈值标红需人工确认） | `bundle --profile watch` + `tools/run_watch_rule.py` / `tools/research_index.py` |
| `fin-deep-research` | 深度对抗研报：单次 `deep` bundle 落盘 + 四职能（产业链咽喉 / 竞争护城河管理层 / 财务估值三维翻转 / 空头证伪 Hard Gate）+ 三阶段反锚定 + 末尾分歧表 + 数字审计闸门 | `bundle --profile deep --detail full --out ...` / `verify-data --mode terminal-value` / `--mode audit-report` |

Each skill keeps its schemas under its own `skills/<fin-name>/references/`. Authoritative description per skill is in its SKILL.md frontmatter — read that, not this table, when picking parameters.

## CLI 子命令速查（26 个）

业务取数：`stock-data` · `market-data` · `portfolio-data` · `backtest-data` · `strategy-analyze` · `disclosure-data` · `sentiment-data` · `estimate-data` · `earnings-data` · `valuation-data` · `voice-data` · `funda-data` · `options-data` · `saas-valuation-data` · `twstock-data` · `verify-data` · `quality-screen-data`

NotebookLM：`notebook-init` · `notebook-sync` · `notebook-list` · `notebook-ask` · `notebook-delete`

Meta / 复合取数：`capabilities` · `describe` · `doctor` · `bundle`

## Operating contract for every skill

1. **Bundle in, analysis out.** The CLI returns raw data. Never paste JSON back to the user. Read `quote / trend / volume / pattern / liquidity / capital_flow` (etc.) and write your own judgment.
2. **`kind` field first** for `fin-stock` bundles — `stock` / `etf` / `fund` have different field sets. Don't apply MA/MACD/RSI to a `fund` (no OHLCV). In `bundle`, fund slots are `not_applicable`.
3. **`error` slots and non-ok `slot_meta` are normal.** A bundle may have `{"error": "..."}` in any slot or `status != ok` — surface that the data is missing rather than fabricating around it. Data failure must never be silently interpreted as "no risk". Check `sufficiency.level` (`complete` / `degraded` / `insufficient`).
4. **Don't auto-enable `--intel`** (in `fin-stock`). Only when the user explicitly asks for "深度调研 / 详细分析 / 多维度". Do not escalate a simple quote request beyond `bundle --profile snapshot`.
5. **Coverage limits to remember without checking docs:**
   - `fin-disclosure`, `fin-sentiment`, `fin-notebook` → A 股 only
   - `fin-funda`, `fin-options`, `saas-valuation` → US 仅
   - `twstock-data` → 台股（TWSE / TPEx，4 位代码，币种 TWD）only；输入 token 放 env `FINMIND_TOKEN` 或 `local/finmind_token.txt`（已 gitignore）
   - `fin-stock`, `fin-market`, `fin-strategy`, `fin-estimates`, `fin-valuation`, `fin-earnings` → multi-region

### 规则引擎与报告数字审计（Phase 2）

- **统一 YAML 规则**：`watchlist/rules/<code>_<name>.yaml`（`src/services/watch_rules.py`），价格触发器 T1/T2/T3 + `invalidation`、公告关键词、关键数据槽 `quality_checks`、稳定假设 ID `H1..Hn` 与 `thesis_baseline`。
- **确定性评估**：`tools/run_watch_rule.py --rule <yaml> [--json] [--bundle file.json]` 退出码 `0=静默 / 10=需 agent 复核 / 2=参数或规则错误 / 1=运行失败`；`needs_agent_review=false` 时不要调用 LLM。
- **索引**：`tools/research_index.py [--brief] [--db data/stock_analysis.db]` 输出每 code 的 thesis 版本、活跃/逾期假设数、最新报告日。
- **报告审计**：`scripts/fin verify-data --mode audit-report --audit-action extract --report <md>`，逐条验算后 `--audit-action verdict --results @audited.json`；承重数字（股本/市值/营收/净利/EPS/PE/目标价/止损/生死线等）100% 必查，>5% 或验算失败 → `FAIL`，1%–5% → `REVIEW`；一般数字 15% 可复现抽样（同报告 SHA-256 派生 seed）。

### 终值三维翻转、台股月营收、产业链主题与深度研报（Phase 3）

- **终值三维翻转**：`scripts/fin verify-data --mode terminal-value --roic 0.20 --g 0.04 --r 0.10 --mcap 1000 --terminal-profit 120`。公式 `PE_exit = (1 - g/ROIC)/(r - g)`（Decimal 精确比值）；`roic/g/r/target_irr/delta_*` 一律**小数**（`0.20` = 20%），任何比率绝对值 > 1 显式拒绝（绝不静默换算）。非法边界（`r<=g` / `ROIC<=0` / `g>=ROIC` / `r<=0`）返回 `result.ok=false` + `model_invalid_reason`，绝不抛异常或给负 PE。输出 `exit_pe` / `reinvestment_rate` / `implied_payout`、隐含 `price_cagr` 与可选 `payout_ratio` 简化加总 `total_irr`（未计股息再投资）、ROIC/g/r 各 ±delta 的 `flip` 矩阵（`--target-irr` 默认 `r`），以及始终非空的 `roic_judgment_warning`（稳态 ROIC 是主观判断，不替代商业判断）。
- **台股正式数据源**：`data_provider/twstock_fetcher.py`（FinMind，仅 stdlib/urllib，全网络失败返回 `{"error": ...}` 不抛异常）→ `scripts/fin twstock-data --code 2330 --action revenue --months 13` / `--action quote` / `--action financials` / `--action all` / `--search 台積`。输出显式 `currency: "TWD"`、`observed_at`、`source`；月营收含 MoM / YoY / 累计 YoY（台股每月约 10 日前披露上月营收）。`skill guides`：`fin-bottleneck` 用月营收当作 AI 硬件瓶颈月度领先指标交叉验证。
- **跨标的产业链主题**：`watchlist/themes/*.yaml`（`robot_actuator` 连接 002050 + 601689 共享 `TH-R1/TH-R2`；`ai_hardware_capex` 用 2330/2317/2382 月营收交叉验证美股/A 股 AI 硬件节点）。`watch_rules.load_themes` / `summarize_themes` 暴露 `themes.shared_exposure` 与 `implicit_concentration`；`tools/research_index.py` 每个 code 带 `themes`，顶部 `themes` block 列出共享假设，避免把同主题多标的误当分散。
- **深度对抗研报**：`fin-deep-research`。主流程**只拉一次** `scripts/fin bundle --profile deep --codes <code> --detail full --out research_reports/<code_name>/bundle_<YYYYMMDD>.json`，所有职能视角 / 子 Agent 只读本地 bundle；单会话推演报告头标「单会话四职能推演」。三阶段反锚定：Stage 1 业务/产业链/历史财务 → Stage 2 现价/市值/预期与反向估值 → Stage 3 用户成本与旧论文。强制产出 `research_reports/<code_name>/deep-research-<YYYYMMDD>.md`，末尾附「争议—多方依据—空方依据—未来可验证证据」分歧表；落盘前 `verify-data --mode audit-report` `extract` → `verdict`，`FAIL` 不准出。
- **私密产物边界**：`research_reports/`、`watchlist/reports/`、`local/`、`out/`、`.env*` 已 gitignore；公开代码 / skills / 模板 / themes 不包含个人持仓与研究结论。

### 数据双源交叉纪律

关键数字（营收、市值、EPS、股本、现金流等）出现双源或多源口径时，用 `fin-verify verify-data --mode cross-validate`（`scripts/fin verify-data` 的 `--values` 支持 `@file.json` 与 `-`）：

- **≤ 1%（`tier=pass`）**：通过，可直接使用。
- **1%–5%（`tier=warn`）**：必须在结论中标注差异原因（口径 / 报告期 / 单位 / 汇率）。
- **> 5%（`tier=fail`）** 或零与非零混合无法计算极差：必须回查原始财报 / 交易所数据，不得用中位数硬凑。
- 判断看 `spread_pct`（最大最小双源极差占绝对基准），not just 单个来源相对中位数的偏差。

## Common patterns

- **Symbols**: A 股 6 位代码 (`600519` / `000001` / `300750`); 台股 4 位代码 (`2330` / `2317` / `2382`); US ticker (`AAPL` / `NVDA`); HK `hk00700` 格式
- **Batch**: `--codes 600519,510300,519066,AAPL` mixes kinds in one call; bundle preserves order
- **News slot can rate-limit** (SearXNG upstream); pass `--no-news` if SearXNG is throwing
- **Historical depth**: `--days 60` (default) for short-term, `--days 252` for 1y context
- **JSON args**: literal JSON, `@path/to.json`, or `-` (stdin) — prefer `@file`/`-` for UTF-8 Chinese payloads
- **Where data lives**:
  - `data/stock_analysis.db` — SQLite, historical reports + K-line cache
  - `data/kol/digest/*.json` — KOL digests for `fin-voice`
  - `.env` — `STOCK_LIST` / `STOCK_HOLDINGS` consumed by `fin-portfolio`
  - `watchlist/rules/*.yaml` — 单票论文/规则；`watchlist/themes/*.yaml` — 跨标的产业链主题与共享假设
  - `research_reports/<code_name>/` — 深度研报与 bundle 落盘（gitignored 私密产物）
  - `local/` — 本地 token（如 `local/finmind_token.txt`，gitignored）

## What not to do

- ❌ Dump bundle JSON to the user — they want analysis, not data
- ❌ Hard-code conclusions on top of `{"error": ...}` slots or non-ok `slot_meta`
- ❌ Escalate a simple quote question into `deep` / `--intel` / notebook research
- ❌ Use `fin-stock` for index / market commentary — that's `fin-market`
- ❌ Trigger new backtests through `fin-strategy` skill — it's read-only; new runs go through `BacktestService` / `api/v1/backtest`
- ❌ Apply technical analysis to open-end fund bundles
- ❌ Treat `signal_score` as a directional forecast — it's a composite indicator, not a prediction
- ❌ Bypass `.venv` (system `python3` lacks `pandas` / `newspaper` and will exit 3)
- ❌ Rebuild venv / run `uv sync` on Windows (breaks the WSL-built `.venv`)
- ❌ Put schemas / long references at top-level or move a skill's `references/` outside its own directory

## Memory

Per-user, per-project memory is at `~/.claude/projects/<project-slug>/memory/MEMORY.md` (Claude Code convention). Project-wide guidance lives here in AGENTS.md.

## House style for analysis

The maintainer prefers structural / supply-chain framing — "which layer of the industry chain gets repriced, which upstream node benefits" — over single-name K-line / price-action material. When a stock has a structural story (AI 语料, HBM, fab capex, hyperscaler orders, foundry yields, lead times, regulatory catalyst), lead with that; technicals are a short-term overlay, not the headline.

### Information-confidence grading (A/B/C)

When a conclusion rests on data of uneven reliability, grade and **state** the confidence — don't let a thin-data verdict read as a firm one:

- **A — 数据充裕**: 上市多年、口径清晰。正常下结论，但警惕**共识陷阱**——所有指标都清晰不代表真的确定。
- **B — 需推算**: 数据有限。给每个推算指标标置信度；判断按数据可靠性加权。
- **C — 信息稀缺**: 不勉强填满表格。诚实标「数据不足无法判断 / 灰色地带，需补一手信息」。**「资料少」不等于「看不懂」，更不等于「否决」**——别因为填不满表格就判否。

`fin-quality` (`confidence` 字段) 和 `fin-verify` (Benford `sample_size` < 50 → `ok: null`) 已机器化输出这个分级；其余 skill 在散文里手动标注。`{"error": ...}` slot / `slot_meta.status` 同理——缺数据就说缺，不要绕着它编。
