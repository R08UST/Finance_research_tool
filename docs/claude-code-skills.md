# Claude Code Skill 接入

本仓库提供两个**自然语言自动触发**的 Claude Code skill。在 Claude Code 中说人话即可驱动股票数据查询，**分析由 Claude 直接基于数据完成**，不依赖项目侧的 LLM key。

| Skill | 触发示例 | 调用入口 |
|---|---|---|
| `analyze-stock` | "帮我分析下 600519"、"看看 hk00700 和 AAPL"、"519066 这只基金怎么样"、"深度调研 600519" | `python -m ai_cli stock-data --codes ... [--intel]` |
| `market-review` | "今天大盘怎么样"、"帮我复盘下今天" | `python -m ai_cli market-data` |
| `analyze-portfolio` | "我现在持仓怎么样"、"浮盈多少"、"我的仓位集中度高吗"、"离止损还多远" | `python -m ai_cli portfolio-data [...]` |
| `backtest` | "bull_trend 历史胜率怎么样"、"600519 之前的分析准不准"、"项目里都有哪些策略"、"系统整体回测指标" | `python -m ai_cli backtest-data [--strategy id \| --stock code \| --list-strategies]` |

`analyze-stock` 同时支持 **个股 / ETF / 开放式基金**（详见下文 `kind` 字段）。`--intel` flag 触发多维度深度调研（机构分析 / 风险 / 公告 / 业绩预期 / 行业地位 / 龙头题材），**慢约 30 秒**。

## 架构：data-layer skill

这两个 skill 的核心设计是**职责分离**：

```
用户问 → Claude 决定调 skill → CLI 拉数据（行情/K线/指标/新闻）→ Claude 基于数据写分析
```

- Python 端只跑**纯数据**：`src/agent/tools/*` 下的 quote / history / trend / volume / pattern / info / chip / capital_flow / news / indices / sectors。这些 handler 全部是已有产出，零 LLM 调用。
- **分析与建议由 Claude 自己完成**：你看到的回复中的"短中期判断 / 买卖点位 / 风险提示"是 Claude 基于客观指标推出来的，不是项目侧另一个 LLM 的二手结论。
- **不需要配 `LLM_API_KEY`**：CLI 跑不动 LLM，自然不需要。

> 项目主链路（`main.py` / 定时分析任务）仍然走完整 LLM pipeline，那是给非 agent 场景用的，**本 skill 是另一条路径**，互不影响。

## 目录布局

```
ai_cli/
├── __init__.py / __main__.py / cli.py
├── skills/
│   ├── README.md                       # 4 skill 加载指南 + 维护工具说明
│   ├── _validate.py                    # frontmatter linter
│   ├── _package.py                     # 打包 .zip（用于 claude.ai 上传）
│   ├── analyze-stock/
│   │   ├── SKILL.md                    # frontmatter + 操作手册
│   │   └── references/bundle-schema.md # 详细 JSON schema（按需 Read）
│   ├── market-review/{SKILL.md, references/output-schema.md}
│   ├── analyze-portfolio/{SKILL.md, references/snapshot-schema.md}
│   └── backtest/{SKILL.md, references/output-schema.md}
└── tests/
    ├── test_cli_contract.py
    └── test_cli_partial_failure.py

.claude/skills/
├── analyze-stock       → ../../ai_cli/skills/analyze-stock      (软链接)
├── market-review       → ../../ai_cli/skills/market-review      (软链接)
├── analyze-portfolio   → ../../ai_cli/skills/analyze-portfolio  (软链接)
└── backtest            → ../../ai_cli/skills/backtest           (软链接)
```

每个 skill 文件夹符合 [Anthropic Agent Skills 标准](https://docs.anthropic.com/en/docs/agents-and-tools/agent-skills)：`SKILL.md` 里 frontmatter（name + description）+ 操作手册，详细 JSON schema 拆到 `references/` 由 Agent 按需 Read。详见 [`ai_cli/skills/README.md`](../ai_cli/skills/README.md)。

`.claude/skills/<name>` 是 Claude Code 自动发现的固定位置；通过软链接指向 `ai_cli/skills/<name>`，让 skill 文档与 CLI 实现住在一起。

## 直接使用 CLI

```bash
# 个股 / ETF / 基金 原始数据
python -m ai_cli stock-data --codes 600519
python -m ai_cli stock-data --codes 600519,hk00700,AAPL,510300,519066
python -m ai_cli stock-data --codes 600519 --no-news       # 跳新闻
python -m ai_cli stock-data --codes 600519 --days 120
python -m ai_cli stock-data --codes 600519 --intel         # 深度调研（慢 ~30s）

# 大盘原始数据
python -m ai_cli market-data
python -m ai_cli market-data --region us
python -m ai_cli market-data --top-n 15

# 持仓 + 风险快照
python -m ai_cli portfolio-data
python -m ai_cli portfolio-data --account-id 1 --include-positions
python -m ai_cli portfolio-data --cost-method avg --as-of 2026-04-20

# 回测摘要（只读，不会触发新回测）
python -m ai_cli backtest-data                              # 整体
python -m ai_cli backtest-data --strategy bull_trend        # 按策略
python -m ai_cli backtest-data --stock 600519 --limit 20    # 按个股
python -m ai_cli backtest-data --list-strategies            # 列出 11 个策略 id
```

等价写法：`python ai_cli/cli.py <subcommand> ...`

## 输出契约

- **stdout**：单行 JSON（便于直接 `| jq`）；`run()` 在业务调用期间把 `sys.stdout` 重定向到 stderr，挡住 baostock 等第三方库的 stray `print()`
- **stderr**：日志（`LOG_LEVEL` 默认 `WARNING`）
- **副作用**：不调 LLM，不发通知；新闻搜索会触发 SearXNG 网络请求并写入本地数据库缓存
- **错误模型**：每个数据子模块单独 fallback，失败的 slot 返回 `{"error": "..."}`，bundle 仍会发出。整体 `errors[]` 只在某只股票**所有**数据源都失败时填入（`code: "NO_DATA"`）

### `stock-data` bundle（按 `kind` 分形）

| `kind` | 适用代码 | 字段集 |
|---|---|---|
| `stock` | A 股普通股票（60xxxx/30xxxx/00xxxx/68xxxx）、港股（HK00700）、美股（AAPL） | quote / history / trend / volume / pattern / info / chip / capital_flow / news |
| `etf` | 51/52/56/58/15/16/18 开头的 ETF / LOF | 同上（OHLCV 完整）；info.pe/pb/板块归属通常空 |
| `fund` | 519/110/070/040/080/090/217/270/320/470/481/540/590 开头的开放式基金 | **info / nav / holdings**（**不**含 quote/history/trend 等 OHLCV 字段） |

```jsonc
// kind == "stock" 或 "etf"
{
  "code": "600519",
  "kind": "stock",
  "quote":   { 实时行情 },
  "history": { K 线列表 },
  "trend":   { MA / MACD / RSI / 支撑压力 / 信号 },
  "volume":  { 量能分析 },
  "pattern": { K 线形态 },
  "info":    { 估值 / 板块归属 },
  "chip":    { 筹码分布 },
  "capital_flow": { 资金流 },
  "news":    { 新闻列表 }   // --no-news 时无此字段
}

// kind == "fund"
{
  "code": "519066",
  "kind": "fund",
  "info":     { name / type / scale / manager / company / inception_date / strategy / benchmark },
  "nav":      { rows / latest_date / latest_unit_nav / returns_pct{1d,1w,1m,3m,6m,1y} / data[] },
  "holdings": { as_of_quarter / top_holdings_weight_total_pct / top_holdings[{stock_code, stock_name, weight_pct}] }
}
```

### `market-data` bundle

```jsonc
{
  "ok": true,
  "command": "market-data",
  "as_of": "...",
  "region": "cn",
  "indices": { "indices": [上证 / 深证 / 创业 / 沪深300 / ...] },
  "sectors": { "top_sectors": [...], "bottom_sectors": [...] },
  "errors": []
}
```

## 退出码

| Code | 含义 |
|---|---|
| 0 | 至少一只 / 一边数据拿到了 |
| 1 | 全部失败 |
| 2 | 参数错误（argparse） |
| 3 | 项目依赖缺失（`pip install -r requirements.txt` 后重试） |

## 测试

```bash
python -m pytest ai_cli/tests/ -v
```

- 37 条用例，全部 mock `src/agent/tools/*` 的 handler，标记 `@pytest.mark.unit`
- 覆盖：stock/etf/fund 三种 kind 路由、code 分类器（`519` 不被误判为 ETF）、stdout 卫生（含第三方 print 重定向）、`--no-news` / `--intel`、批量、部分失败、全部失败、依赖缺失（exit 3）、`portfolio-data`（成功/失败/not_supported/参数透传）、`backtest-data`（overall / strategy / stock / list-strategies / info-not-error / hard-error）

## 设计原则

- **不动现有业务代码**：`analyzer_service.py` / `main.py` / `pyproject.toml` 全部零改动
- **不引入新依赖**：仅 stdlib（argparse、json、logging）+ 已有 `src/agent/tools/*`
- **JSON 走 stdout、日志走 stderr**
- **不调 LLM**：CLI 永远只取数据，分析交给调用方
- **frontmatter 自动触发**：与现有 `.claude/skills/` 下的 `analyze-issue` / `analyze-pr` / `fix-issue`（斜杠命令风格）不同，本系列依赖 frontmatter `description` 由 Claude 自动选择

## 排查

| 现象 | 排查方向 |
|---|---|
| Claude 不触发 skill | 检查 `.claude/skills/<name>` 软链接是否存在；`git config core.symlinks` 在 Windows 上需要为 true |
| stdout 不是合法 JSON | 通常是底层模块写了 stdout；查看 stderr 日志定位 `print()` 来源 |
| `exit 3 DEPENDENCY_MISSING` | 依赖未装：`pip install -r requirements.txt` 或 `uv pip install -r requirements.txt` |
| SearXNG 全限流 → news 字段全 error | 加 `--no-news` 跳过；或在 `.env` 配 SearXNG / Bocha / Brave / Tavily 的 key |
| capital_flow / fundamental 大量 failed | 数据源未配（如 Tushare token）或限流；Claude 应在分析中明确告知用户数据缺失，不要硬编结论 |

## 后续可能演进

- MCP Server 模式：把 stock-data / market-data 包成 MCP tools 给 Cursor / Claude Desktop / 其他 Agent 使用
- 历史查询 skill：让 AI 用结构化方式查 SQLite 历史报告
- 自选股 skill：基于 `.env` 的 `STOCK_LIST` 提供一键分析全部自选

不动现有契约，等当前版本验证后再迭代。
