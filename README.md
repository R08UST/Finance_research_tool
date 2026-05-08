# Finance_research_tool

A self-contained **data-layer agent toolkit** for A-share / HK / US stocks, ETFs, open-end funds, portfolios, and backtests. Bundles a Python CLI plus 7 [Anthropic Agent Skills](https://docs.anthropic.com/en/docs/agents-and-tools/agent-skills) so any compatible agent host (Claude Code / Codex / Cursor / OpenCode / Gemini CLI) can ingest market data and write the analysis itself.

> **No LLM key required on this side.** The CLI returns raw quotes / K-line / NAV / indicators / news / disclosures / sentiment as JSON — the calling agent does the reasoning.

## What's in the box

| Skill | Triggers (natural language) | CLI subcommand |
|---|---|---|
| `analyze-stock` | "帮我分析下 600519" / "看看 hk00700 和 AAPL" / "519066 这只基金怎么样" | `python -m ai_cli stock-data --codes ...` |
| `market-review` | "今天大盘怎么样" / "帮我复盘下今天" / "美股昨晚什么情况" | `python -m ai_cli market-data` |
| `analyze-portfolio` | "我现在持仓怎么样" / "浮盈多少" / "离止损还多远" | `python -m ai_cli portfolio-data` |
| `backtest` | "bull_trend 历史胜率怎么样" / "项目里都有哪些策略" | `python -m ai_cli backtest-data ...` |
| `strategy-analysis` | "用 chan_theory 看 600519" / "按 SEPA 这只能买吗" / "以箱体震荡评 510300" | `python -m ai_cli strategy-analyze --code ... --strategy ...` |
| `analyze-disclosure` | "600519 最近有什么公告" / "有没有大股东减持" / "最近的财报披露" | `python -m ai_cli disclosure-data --code ...` |
| `analyze-sentiment` | "茅台散户情绪怎么样" / "雪球热不热" / "东财热度榜上的位置" | `python -m ai_cli sentiment-data --code ...` |
| `notebook-research` | "深度研究 600519" / "把茅台五粮液都放进白酒 notebook" | `python -m ai_cli notebook-sync --codes ...` |

`analyze-stock` covers individual stocks, ETFs, and open-end mutual funds in one command — bundles are tagged with a `kind` field (`stock` / `etf` / `fund`) so the agent reads the right slots.

`strategy-analysis` returns the YAML rubric of one of [11 built-in strategies](strategies/) plus the data slots that strategy needs; the agent applies the rubric to the data. `analyze-disclosure` and `analyze-sentiment` are A-share-only (data sources don't cover HK / US).

## Install

```bash
git clone <this-repo>
cd Finance_research_tool

python -m venv .venv && source .venv/bin/activate     # or: uv venv && source .venv/bin/activate
pip install -r requirements.txt
```

Smoke-check:

```bash
python -m ai_cli backtest-data --list-strategies
python -m ai_cli market-data --region cn
```

## Plug into an agent host

Each host has a manifest at the repo root pointing `skills` → `./ai_cli/skills/`:

| Host | Install command |
|---|---|
| Claude Code | `/plugin install git+<this-repo-url>` |
| OpenAI Codex CLI | `/plugins`, search & install |
| Cursor | `/add-plugin <this-repo-url>` |
| OpenCode | add to `opencode.json`'s `plugin` array — see [`.opencode/INSTALL.md`](.opencode/INSTALL.md) |
| Gemini CLI | `gemini extensions install <this-repo-url>` |

**Runtime prerequisite for every host**: the agent must execute the CLI commands from this repo's root (or with this directory on `PYTHONPATH`), with the venv activated. Plugin manifests register skill metadata; they do not bundle the Python runtime.

### Plugin variants (slim install)

Don't need the full pack? Two scoped variants ship as zipped plugin trees on every GitHub Release:

| Variant | Skills | Release asset |
|---|---|---|
| `finance-data` | analyze-stock, market-review, analyze-disclosure, analyze-sentiment, strategy-analysis | `finance-data.zip` |
| `finance-portfolio` | analyze-portfolio, backtest | `finance-portfolio.zip` |

`finance-data` is fully self-contained (data + market read-only). `finance-portfolio` requires a populated SQLite portfolio DB plus `.env` (STOCK_LIST / STOCK_HOLDINGS).

Download the variant zip from the [Releases page](../../releases), extract, and point your agent host at the resulting directory (each variant has its own `.claude-plugin/`, `.codex-plugin/`, `.cursor-plugin/`, `gemini-extension.json`).

To build the variants locally for inspection or development:

```bash
python tools/build_plugin_variants.py            # outputs ./plugins/ (git-ignored)
python tools/build_plugin_variants.py --out dist/plugin-variants
```

The `release-skills` workflow regenerates and re-zips the variants on every `v*` tag, so the Release assets always match `ai_cli/skills/`.

## Direct CLI usage

```bash
# Individual stocks / ETFs / funds (mixed batch OK)
python -m ai_cli stock-data --codes 600519
python -m ai_cli stock-data --codes 600519,hk00700,AAPL,510300,519066
python -m ai_cli stock-data --codes 600519 --no-news        # skip news
python -m ai_cli stock-data --codes 600519 --days 120
python -m ai_cli stock-data --codes 600519 --intel          # 6-dim deep research, ~30s

# Market recap
python -m ai_cli market-data
python -m ai_cli market-data --region us
python -m ai_cli market-data --top-n 15

# Portfolio + risk snapshot
python -m ai_cli portfolio-data
python -m ai_cli portfolio-data --account-id 1 --include-positions
python -m ai_cli portfolio-data --cost-method avg --as-of 2026-04-20

# Backtest summary (read-only — does not run new backtests)
python -m ai_cli backtest-data
python -m ai_cli backtest-data --strategy bull_trend
python -m ai_cli backtest-data --stock 600519 --limit 20
python -m ai_cli backtest-data --list-strategies     # 11 built-in strategies

# Strategy analysis (rubric + data; LLM applies the rubric)
python -m ai_cli strategy-analyze --list-strategies
python -m ai_cli strategy-analyze --code 600519 --strategy chan_theory
python -m ai_cli strategy-analyze --code AAPL --strategy bull_trend --days 120

# A-share disclosures (cninfo filings)
python -m ai_cli disclosure-data --code 600519
python -m ai_cli disclosure-data --code 600519 --days 365 --limit 100

# A-share retail sentiment proxies
python -m ai_cli sentiment-data --code 600519

# NotebookLM 深度研究（首次需 notebook-init 浏览器登录；约 200 MB chromium 二进制由 init 自动安装）
python -m ai_cli notebook-init
python -m ai_cli notebook-sync --codes 600519
python -m ai_cli notebook-sync --codes 002594,300750 --notebook-name "新能源车 2026"
python -m ai_cli notebook-list
python -m ai_cli notebook-ask --code 600519 --q "近 3 年关联交易变化"
python -m ai_cli notebook-delete --code 600519
```

Equivalent: `python ai_cli/cli.py <subcommand> ...`

## Output contract

- **stdout**: a single line of JSON (so `| jq` works directly). Stray third-party `print()` calls (e.g. baostock's `login success!`) are diverted to stderr.
- **stderr**: logs (`LOG_LEVEL` defaults to `WARNING`).
- **Side effects**: no LLM calls; news search may hit SearXNG / Tavily / Brave / Bocha and cache results in a local SQLite file.
- **Error model**: per-slot fallback. A failed slot becomes `{"error": "..."}` inside the bundle; bundle is still emitted. Top-level `errors[]` is populated only when every data source for a code fails (`code: "NO_DATA"`).
- **Exit codes**: 0 = at least one slot succeeded, 1 = total failure, 2 = argparse, 3 = dependency missing.

Detailed JSON schemas live in each skill's `references/` folder.

## Repo layout

```
ai_cli/
├── cli.py                     CLI entry; subcommand dispatch
├── __main__.py                python -m ai_cli
├── skills/
│   ├── analyze-stock/SKILL.md + references/
│   ├── market-review/         (similarly)
│   ├── analyze-portfolio/
│   ├── backtest/
│   ├── _validate.py           lints SKILL.md frontmatter + plugin manifests
│   └── _package.py            zips each skill for upload
└── tests/                     pytest unit tests (mocks every handler)

src/
├── agent/tools/               pure-data handlers (analysis, backtest, fund, ...)
├── repositories/              SQLAlchemy DAO
├── services/                  PortfolioService, BacktestService, history loader
├── data/                      stock-name → code map
├── core/backtest_engine.py    backtest evaluator
├── stock_analyzer.py          MA / MACD / RSI / pattern computation
├── search_service.py          news search abstraction
├── storage.py                 SQLite ORM
└── config.py                  env-var driven config

data_provider/                 multi-source fetchers (efinance / akshare / baostock / pytdx / tushare / yfinance / longbridge / tickflow) with auto-fallback

strategies/                    11 built-in YAML strategy descriptors

.claude-plugin/   Claude Code manifest
.codex-plugin/    Codex CLI manifest
.cursor-plugin/   Cursor manifest
.opencode/        OpenCode install instructions
gemini-extension.json   Gemini CLI manifest

tools/build_plugin_variants.py  generates slim variants (git-ignored ./plugins/)
                                — finance-data + finance-portfolio
                                — released as zipped assets, not committed

.github/workflows/
├── skill-lint.yml             validates SKILL.md frontmatter on PR / push
└── release-skills.yml         packages skills + variants on tag push, attaches to release
```

## CI

- **`skill-lint`** runs `python ai_cli/skills/_validate.py` on every PR that touches a skill or manifest. The validator checks SKILL.md frontmatter (`name` / `description` / size limits) and host manifests.
- **`release-skills`** triggers on tag push (`v*`). It validates, runs `_package.py` to zip each skill, runs `tools/build_plugin_variants.py` to materialize the slim variants, and attaches all artifacts to the GitHub release.

Run locally:

```bash
python ai_cli/skills/_validate.py        # lint
python ai_cli/skills/_package.py         # zip each skill into ai_cli/skills/_dist/
python tools/build_plugin_variants.py    # regenerate plugins/ trees
```

## License

MIT — see the upstream [`daily_stock_analysis`](https://github.com/ZhuLinsen/daily_stock_analysis) project for original authorship.
