# Finance_research_tool

A self-contained **data-layer agent toolkit** for A-share / HK / US stocks, ETFs, open-end funds, portfolios, and backtests. Bundles a Python CLI plus 17 top-level `fin-*` [Anthropic Agent Skills](https://docs.anthropic.com/en/docs/agents-and-tools/agent-skills) (a thin `fin-guide` router + 16 atomic skills) so any compatible agent host (Claude Code / Codex / Cursor / OpenCode / Gemini CLI) can ingest market data and write the analysis itself.

> **No LLM key required on this side.** The CLI returns raw quotes / K-line / NAV / indicators / news / disclosures / sentiment as JSON — the calling agent does the reasoning.

## What's in the box

Two-layer skills under top-level `skills/` (all `fin-*`; long schemas stay inside each skill's own `references/`):

| Skill | Triggers (natural language) | CLI subcommand |
|---|---|---|
| `fin-guide` | router + offline capability discovery; simple quote → `bundle --profile snapshot` and stop | `bundle` / `capabilities` / `describe` / `doctor` |
| `fin-stock` | "帮我分析下 600519" / "看看 hk00700 和 AAPL" / "519066 这只基金怎么样" | `stock-data --codes ...` |
| `fin-market` | "今天大盘怎么样" / "帮我复盘下今天" / "美股昨晚什么情况" | `market-data` |
| `fin-portfolio` | "我现在持仓怎么样" / "浮盈多少" / "离止损还多远" | `portfolio-data` |
| `fin-strategy` | "bull_trend 历史胜率怎么样" / "用 chan_theory 看 600519" / "都有哪些策略" | `backtest-data ...` / `strategy-analyze ...` |
| `fin-disclosure` | "600519 最近有什么公告" / "有没有大股东减持" | `disclosure-data --code ...` |
| `fin-sentiment` | "茅台散户情绪怎么样" / "东财热度榜上的位置" | `sentiment-data --code ...` |
| `fin-voice` | "KOL 怎么说 NVDA" / "新闻和散户声音交叉" | `voice-data --ticker ...` |
| `fin-earnings` | "财报什么时候" / "这次财报超预期吗" | `earnings-data --code ...` |
| `fin-estimates` | "一致预期多少" / "评级有没有上调" | `estimate-data --code ...` |
| `fin-valuation` | "估值合理吗" / "DCF 值多少" / "CRM 估值压缩到什么程度" | `valuation-data ...` / `saas-valuation-data ...` |
| `fin-quality` | "排雷" / "公司质量初筛" | `quality-screen-data --codes ...` |
| `fin-verify` | "验算市值/PE" / "多源财务对不上" / "Benford 检测" | `verify-data --mode ...` |
| `fin-funda` | "AAPL 最近的 10-Q" / "SEC filings" | `funda-data --ticker ...` |
| `fin-options` | "AAPL covered call payoff" | `options-data --ticker ... --strategy ...` |
| `fin-notebook` | "深度研究 600519" / "把茅台放进 notebook" | `notebook-sync --codes ...` |
| `fin-bottleneck` | "AI 基建哪一环卡脖子" / "二三线隐形冠军" | — (methodology skill) |

`fin-stock` covers individual stocks, ETFs, and open-end mutual funds in one command — bundles are tagged with a `kind` field (`stock` / `etf` / `fund`) so the agent reads the right slots (and never applies technical analysis to `fund`).

`fin-strategy` returns the YAML rubric of one of [11 built-in strategies](strategies/) plus the data slots that strategy needs; the agent applies the rubric to the data. `fin-disclosure`, `fin-sentiment`, and `fin-notebook` are A-share-only (data sources don't cover HK / US).

## Install

```bash
git clone <this-repo>
cd Finance_research_tool

python -m venv .venv && source .venv/bin/activate     # or: uv venv && source .venv/bin/activate
pip install -r requirements.txt
# or install the project + one data backend:
# pip install -e ".[data-cn]"     # akshare / efinance / baostock / pytdx
# pip install -e ".[data-all]"    # + yfinance / tushare
```

All commands go through the unified executors at the repo root, which lock `.venv/bin/python` (no system Python fallback):

- **Windows PowerShell / cmd.exe**: `scripts\fin.cmd <subcommand> [args...]`
- **Git Bash / WSL / Linux / macOS**: `scripts/fin <subcommand> [args...]`

Smoke-check (offline):

```bash
scripts/fin capabilities
scripts/fin describe stock-data
scripts/fin doctor --offline
```

## Plug into an agent host

Each host has a manifest at the repo root pointing `skills` → `./skills/`:

| Host | Install command |
|---|---|
| Claude Code | `/plugin install git+<this-repo-url>` |
| OpenAI Codex CLI | `/plugins`, search & install |
| Cursor | `/add-plugin <this-repo-url>` |
| OpenCode | add to `opencode.json`'s `plugin` array — see [`.opencode/INSTALL.md`](.opencode/INSTALL.md) |
| Gemini CLI | `gemini extensions install <this-repo-url>` |

**Runtime prerequisite for every host**: the agent must execute the CLI commands from this repo's root (or with this directory on `PYTHONPATH`), with the venv available. Plugin manifests register skill metadata; they do not bundle the Python runtime.

For local host discovery without plugin install, mirror the top-level skills into `.claude/skills/` (or `.agents/skills/`):

```bash
python scripts/sync_host_skills.py                  # -> .claude/skills/
python scripts/sync_host_skills.py --host agents    # -> .agents/skills/
python scripts/sync_host_skills.py --check          # drift detection
```

Synced host directories are not committed; `--force` overwrites targets whose mtime is newer than the source.

## Composite bundle fetch (`bundle`)

One scenario request = one CLI call with a shared in-call cache, unified slot metadata and a sufficiency verdict:

```bash
scripts/fin bundle --profile <snapshot|watch|screen|pulse|earnings|deep> \
  --codes 600519 [--detail summary|evidence|full] [--days N] [--out bundle.json]
```

| profile | slots |
|---|---|
| `snapshot` | quote + trend (history fetched once internally) |
| `watch` | quote + 70d history + trend + chip + 30d disclosure + sentiment |
| `screen` | quote + quality_screen + valuation + 30d disclosure |
| `pulse` | quote + 65d history + trend + capital_flow + chip + 14d disclosure + sentiment + voice + benchmark |
| `earnings` | quote + earnings + estimates + 60d disclosure (A 股) / funda (US) |
| `deep` | quote + 252d history + trend + quality_screen + valuation + estimates + earnings + disclosure/funda + sentiment/voice |

- Duplicate raw fetches are avoided: history is fetched once at the longest window and reused by `trend`; `voice` reuses/populates the same `sentiment` / `news` cache entries as the top-level slots.
- Every slot has `slot_meta[slot]` = `status` (`ok` / `missing` / `stale` / `failed` / `not_applicable`), `source`, `observed_at`, `fetched_at`, `retryable`, `recovery`; top-level `sufficiency` = `level` (`complete` / `degraded` / `insufficient`), `missing_critical`, `missing_optional`.
- `--detail` shapes stdout (`summary` / `evidence` / `full`); `--out` always writes the **full** bundle JSON to disk while stdout remains a single-line JSON payload at the requested detail level.
- Open-end funds (`kind=fund`) mark stock-only slots `not_applicable`.

## Direct CLI usage

```bash
# Individual stocks / ETFs / funds (mixed batch OK)
scripts/fin stock-data --codes 600519
scripts/fin stock-data --codes 600519,hk00700,AAPL,510300,519066
scripts/fin stock-data --codes 600519 --no-news        # skip news
scripts/fin stock-data --codes 600519 --days 120
scripts/fin stock-data --codes 600519 --intel          # 6-dim deep research, ~30s

# Market recap
scripts/fin market-data
scripts/fin market-data --region us
scripts/fin market-data --top-n 15

# Portfolio + risk snapshot
scripts/fin portfolio-data
scripts/fin portfolio-data --account-id 1 --include-positions
scripts/fin portfolio-data --cost-method avg --as-of 2026-04-20

# Backtest summary (read-only — does not run new backtests)
scripts/fin backtest-data
scripts/fin backtest-data --strategy bull_trend
scripts/fin backtest-data --stock 600519 --limit 20
scripts/fin backtest-data --list-strategies     # 11 built-in strategies

# Strategy analysis (rubric + data; LLM applies the rubric)
scripts/fin strategy-analyze --list-strategies
scripts/fin strategy-analyze --code 600519 --strategy chan_theory
scripts/fin strategy-analyze --code AAPL --strategy bull_trend --days 120

# A-share disclosures (cninfo filings)
scripts/fin disclosure-data --code 600519
scripts/fin disclosure-data --code 600519 --days 365 --limit 100

# A-share retail sentiment proxies
scripts/fin sentiment-data --code 600519

# NotebookLM 深度研究（首次需 notebook-init 浏览器登录；约 200 MB chromium 二进制由 init 自动安装）
scripts/fin notebook-init
scripts/fin notebook-sync --codes 600519
scripts/fin notebook-sync --codes 002594,300750 --notebook-name "新能源车 2026"
scripts/fin notebook-list
scripts/fin notebook-ask --code 600519 --q "近 3 年关联交易变化"
scripts/fin notebook-delete --code 600519
```

Run `scripts/fin capabilities` for every subcommand's markets / asset kinds / cost / side effects, and `scripts/fin describe <subcommand>` for exact parameter schemas and examples.

## Output contract

- **stdout**: a single line of JSON (so `| jq` works directly). Stray third-party `print()` calls (e.g. baostock's `login success!`) are diverted to stderr.
- **stderr**: logs (`LOG_LEVEL` defaults to `WARNING`).
- **Side effects**: no LLM calls; news search may hit SearXNG / Tavily / Brave / Bocha and cache results in a local SQLite file.
- **Error model**: per-slot fallback. A failed slot becomes `{"error": "..."}` inside the bundle; bundle is still emitted. Top-level `errors[]` is populated only when every data source for a code fails (`code: "NO_DATA"`).
- **Exit codes**: 0 = at least one slot succeeded, 1 = total failure, 2 = bad args (including unknown `describe` subcommand), 3 = dependency missing / missing interpreter.

Detailed JSON schemas live in each skill's `references/` folder.

## Repo layout

```
ai_cli/
├── cli.py                     CLI entry; subcommand dispatch (25 subcommands)
├── capabilities.py            offline capabilities / describe / doctor
├── __main__.py                python -m ai_cli
└── tests/                     pytest unit tests (mocks every handler)

src/
├── agent/tools/               pure-data handlers (analysis, backtest, fund, ...)
├── repositories/              SQLAlchemy DAO
├── services/                  PortfolioService, BacktestService, bundle_service, ...
├── data/                      stock-name → code map
├── core/backtest_engine.py    backtest evaluator
├── stock_analyzer.py          MA / MACD / RSI / pattern computation
├── search_service.py          news search abstraction
├── storage.py                 SQLite ORM
└── config.py                  env-var driven config

skills/
├── fin-guide/SKILL.md         thin router (simple quote -> bundle snapshot -> stop)
├── fin-stock/SKILL.md + references/
├── fin-valuation/ ...         each skill owns its own references/
└── fin-bottleneck/ ...        16 atomic fin-* skills in total

scripts/
├── fin                        Git Bash / WSL / Linux / macOS executor (locks .venv)
├── fin.cmd                    Windows cmd / PowerShell executor
└── sync_host_skills.py        mirror skills/fin-* into .claude/skills or .agents/skills

data_provider/                 multi-source fetchers (efinance / akshare / baostock / pytdx / tushare / yfinance / longbridge / tickflow) with auto-fallback

strategies/                    11 built-in YAML strategy descriptors

.claude-plugin/   Claude Code manifest
.codex-plugin/    Codex CLI manifest
.cursor-plugin/   Cursor manifest
.opencode/        OpenCode install instructions
gemini-extension.json   Gemini CLI manifest

tools/
├── validate_skills.py         lint skills/fin-* + host manifests
├── package_skills.py          zip each skill into dist/skills/
└── build_plugin_variants.py   frozen/deprecated stub (exit 2 in v0.4)

.github/workflows/
├── skill-lint.yml             validates SKILL.md frontmatter/body/references + manifests
└── release-skills.yml         validates + packages skill zips on tag push
```

## CI

- **`skill-lint`** runs `python tools/validate_skills.py` on every PR / push that touches `skills/**`, the validator, or host manifests. It checks: frontmatter `name` matches folder and starts with `fin-`, description ≤ 1024 bytes, body ≤ 8192 bytes, no `$PY -m ai_cli` / bare `python -m ai_cli`, every referenced `references/` file resolves inside the same skill, and host manifest `skills` point to `./skills/`.
- **`release-skills`** triggers on tag push (`v*`). It validates, packages each `skills/fin-*` into `dist/skills/*.zip`, and attaches all artifacts to the GitHub release (`fail_on_unmatched_files: true`).

Run locally:

```bash
python tools/validate_skills.py          # lint
python tools/package_skills.py           # zip each skill into dist/skills/
python scripts/sync_host_skills.py --check
```

## License

MIT — see the upstream [`daily_stock_analysis`](https://github.com/ZhuLinsen/daily_stock_analysis) project for original authorship.
