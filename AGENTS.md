# AGENTS.md

Guidance for AI coding agents (Claude Code, OpenAI Codex CLI, Cursor, OpenCode, Gemini CLI) working **inside this repo**. For end-user install / plugin distribution, see `README.md`.

## What this repo is

A **data-layer** agent toolkit for A-share / HK / US equities, ETFs, open-end funds, portfolios, and backtests. The Python CLI under `ai_cli/` returns raw market data as JSON; the calling agent does all reasoning. **No `LLM_API_KEY` is required on this side** — you, the agent, are the analyst.

18 skills live at `ai_cli/skills/<name>/SKILL.md`. Each SKILL.md is a self-contained contract: when to invoke, what CLI to run, how to interpret the bundle.

## Skill discovery — important

The skills under `ai_cli/skills/` are **plugin-distributed assets**, not Claude Code / Codex / Cursor first-class skills *in the working directory*. Concretely:

- If the user has installed this repo as a plugin in their agent host, their host's `Skill` / `activate_skill` tool can find them by `name` — use that path.
- If you are working in this repo **without the plugin installed** (typical when developing the repo itself), the `Skill` tool will return `Unknown skill: <name>`. Do not give up — fall back to the manual workflow:

  1. `Read` the SKILL.md at `ai_cli/skills/<name>/SKILL.md`
  2. Follow its "调用方式" / "Usage" section to run the underlying CLI
  3. Produce analysis per its "你（Claude）的工作" / "Your job" section

  This is functionally equivalent to invoking the skill — SKILL.md *is* the skill's prompt.

Match user intent to skill name by reading the inventory below; do **not** guess from directory names alone.

## Runtime — current working environment (read before touching the venv)

**Status (verified 2026-05-29): the env works. Do NOT rebuild it, do NOT create your own venv, do NOT fall back to a bare `python3`.** Just call the interpreter below through WSL.

- **The live interpreter is `.venv/bin/python`** — a uv-managed CPython **3.11.15** with `pandas 3.0.3` and `akshare 1.18.64` (plus the rest of the `data-cn` stack) installed and importable. This is the one and only interpreter that works for this repo.
- **Ignore `pyvenv.cfg`** — it still claims `/usr/bin/python3.12`, but the venv was rebuilt with uv and the real interpreter is a symlink into `~/.local/share/uv/python/...`. The cfg line is stale cosmetics, not a problem.

### How to run (canonical)

- **From PowerShell / cmd.exe on Windows**: `.venv\Scripts\python.exe` does **not** exist (WSL-built venv), and plain `python -m ai_cli ...` hits the Microsoft Store stub (exit 49). Always shell through WSL with the explicit venv interpreter — **do not** use a `$PY` fallback that can silently resolve to system `python3` (which has neither pandas nor akshare and exits 3):

  ```bash
  wsl -e bash -lc "cd '/mnt/c/Users/<...>/Finance_research_tool' && .venv/bin/python -m ai_cli stock-data --codes 600519"
  ```

- **From WSL / macOS / Linux directly**: `.venv/bin/python -m ai_cli stock-data --codes 600519`.

### Only if it is *actually* broken (exit 3 / `ModuleNotFoundError`)

First confirm it's real: `.venv/bin/python -c "import pandas, akshare"`. If that imports cleanly, the env is fine — your problem is elsewhere (wrong interpreter, network, or a flaky data source), so don't rebuild.

If `.venv/bin/python` genuinely doesn't exist or imports fail, rebuild with **uv** (the lockfile is `uv.lock`):

```bash
uv sync --extra data-cn        # base deps + the CN data stack
```

⚠️ **akshare is an optional extra (`data-cn` / `data-all`), not a base dependency.** Plain `uv sync` installs the core deps but leaves out akshare — and without akshare the K-line `history` slot and `analyze-disclosure` all fail (only the realtime `quote`, which comes from Tencent, still works). Always include `--extra data-cn` (or `--extra data-all` for HK/US extras too). POSIX fallback without uv: `python -m venv .venv && .venv/bin/pip install -r requirements.txt`.

Every skill CLI is a subcommand of `python -m ai_cli`. Output is single-line JSON to stdout. Exit codes: `0` = at least one success, `1` = all failed, `2` = bad args, `3` = missing deps (almost always means a wrong/empty interpreter — see above before rebuilding).

## Skill inventory

| Skill | One-liner | CLI |
|---|---|---|
| `analyze-stock` | A 股 / 港股 / 美股 个股 / ETF / 开放式基金 行情 + 技术面 + 流动性 + 可选相关性 | `stock-data --codes ...` |
| `analyze-portfolio` | 用户当前持仓快照 + 浮盈 + 集中度 + 风险告警（需先录入 STOCK_LIST / STOCK_HOLDINGS） | `portfolio-data` |
| `analyze-disclosure` | A 股个股近期公告（财报 / 减持 / 定增 / 问询函等，巨潮披露） | `disclosure-data --code ...` |
| `analyze-sentiment` | A 股散户情绪代理（东财热度 / 雪球粉丝 / 百度投票） | `sentiment-data --code ...` |
| `analyze-earnings` | 财报前瞻 / 复盘（按距下次 / 上次财报日自动切换 preview / between / recap） | `earnings-data --code ...` |
| `analyze-estimates` | 卖方一致预期 + 评级修正趋势（A 股 akshare / 美港 yfinance） | `estimates-data --code ...` |
| `analyze-valuation` | DCF 两段 + 相对估值 + SOTP 三套口径并给 rubric | `valuation-data --code ...` |
| `analyze-funda` | 美股个股 SEC EDGAR filings 列表（10-K / 10-Q / 8-K / DEF 14A） | `funda-data --ticker ...` |
| `analyze-options` | 美股期权策略 payoff（covered_call / vertical / straddle / iron_condor 等 8 种） | `options-data --ticker ...` |
| `analyze-saas-valuation` | 美股 SaaS 估值压缩（EV/ARR + Rule of 40 + peer 百分位） | `saas-valuation --ticker ...` |
| `analyze-voice` | KOL / News / Crowd 三层声音交叉（依赖 `data/kol/digest/`） | `voice-data --code ...` |
| `market-review` | 大盘 + 板块涨跌复盘（cn / us） | `market-data` |
| `strategy-analysis` | 用 11 个内置策略（缠论 / SEPA / 龙头股 等）评估单只标的 | `strategy-analyze --code ... --strategy ...` |
| `backtest` | 只读已存回测摘要（整体 / 按策略 / 按个股）+ `--list-strategies` | `backtest-data ...` |
| `notebook-research` | 把财报 PDF 推到 Google NotebookLM 做 RAG 深度研究（需 `notebook-init` 登录） | `notebook-sync --codes ...` |
| `verify-data` | 精确十进制验算 + Benford 造假检测（市值 / 估值 / 多源交叉 / 三情景），零依赖 | `verify-data --mode ...` |
| `quality-screen` | 7 条去劣硬指标筛掉「非一流」公司 + A/B/C 数据置信分级（宁可漏网不可误杀） | `quality-screen-data --codes ...` |
| `bottleneck-hunter` | 供应链瓶颈猎手方法论（无 CLI）——从物理咽喉反向找 Layer 2/3 隐形冠军 | —（方法论 skill） |

Authoritative description per skill is in its SKILL.md frontmatter — read that, not this table, when picking parameters.

## Operating contract for every skill

1. **Bundle in, analysis out.** The CLI returns raw data. Never paste JSON back to the user. Read `quote / trend / volume / pattern / liquidity / capital_flow` (etc.) and write your own judgment.
2. **`kind` field first** for `analyze-stock` bundles — `stock` / `etf` / `fund` have different field sets. Don't apply MA/MACD/RSI to a `fund` (no OHLCV).
3. **`error` slots are normal.** A bundle may have `{"error": "..."}` in any slot — surface that the data is missing rather than fabricating around it.
4. **Don't auto-enable `--intel`** (in `analyze-stock`). Only when the user explicitly asks for "深度调研 / 详细分析 / 多维度".
5. **Coverage limits to remember without checking docs:**
   - `analyze-disclosure`, `analyze-sentiment`, `notebook-research` → A 股 only
   - `analyze-funda`, `analyze-options`, `analyze-saas-valuation` → US 仅
   - `analyze-stock`, `market-review`, `strategy-analysis`, `analyze-estimates`, `analyze-valuation`, `analyze-earnings` → multi-region

## Common patterns

- **Symbols**: A 股 6 位代码 (`600519` / `000001` / `300750`); US ticker (`AAPL` / `NVDA`); HK `hk00700` 格式
- **Batch**: `--codes 600519,510300,519066,AAPL` mixes kinds in one call; bundle preserves order
- **News slot can rate-limit** (SearXNG upstream); pass `--no-news` if SearXNG is throwing
- **Historical depth**: `--days 60` (default) for short-term, `--days 252` for 1y context
- **Where data lives**:
  - `data/stock_analysis.db` — SQLite, historical reports + K-line cache
  - `data/kol/digest/*.json` — KOL digests for `analyze-voice` (refresh: `python -m data_provider.kol.runner --target all`)
  - `.env` — `STOCK_LIST` / `STOCK_HOLDINGS` consumed by `analyze-portfolio`

## What not to do

- ❌ Dump bundle JSON to the user — they want analysis, not data
- ❌ Hard-code conclusions on top of `{"error": ...}` slots
- ❌ Use `analyze-stock` for index / market commentary — that's `market-review`
- ❌ Trigger new backtests through `backtest` skill — it's read-only; new runs go through `BacktestService` / `api/v1/backtest`
- ❌ Apply technical analysis to open-end fund bundles
- ❌ Treat `signal_score` as a directional forecast — it's a composite indicator, not a prediction
- ❌ Bypass venv (system `python3` lacks `pandas` / `newspaper` and will exit 3)

## Memory

Per-user, per-project memory is at `~/.claude/projects/<project-slug>/memory/MEMORY.md` (Claude Code convention). Project-wide guidance lives here in AGENTS.md.

## House style for analysis

The maintainer prefers structural / supply-chain framing — "which layer of the industry chain gets repriced, which upstream node benefits" — over single-name K-line / price-action material. When a stock has a structural story (AI 语料, HBM, fab capex, hyperscaler orders, foundry yields, lead times, regulatory catalyst), lead with that; technicals are a short-term overlay, not the headline.

### Information-confidence grading (A/B/C)

When a conclusion rests on data of uneven reliability, grade and **state** the confidence — don't let a thin-data verdict read as a firm one:

- **A — 数据充裕**: 上市多年、口径清晰。正常下结论，但警惕**共识陷阱**——所有指标都清晰不代表真的确定。
- **B — 需推算**: 数据有限。给每个推算指标标置信度；判断按数据可靠性加权。
- **C — 信息稀缺**: 不勉强填满表格。诚实标「数据不足无法判断 / 灰色地带，需补一手信息」。**「资料少」不等于「看不懂」，更不等于「否决」**——别因为填不满表格就判否。

`quality-screen` (`confidence` 字段) 和 `verify-data` (Benford `sample_size` < 50 → `ok: null`) 已机器化输出这个分级；其余 skill 在散文里手动标注。`{"error": ...}` slot 同理——缺数据就说缺，不要绕着它编。
