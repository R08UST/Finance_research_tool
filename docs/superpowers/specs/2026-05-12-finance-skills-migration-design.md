# Finance skills 迁移 — 7 个新 skill 综合设计

**日期**：2026-05-12
**状态**：设计审稿中
**触发**：参考 `himself65/finance-skills` 仓库，把对项目结构性研究价值高的 skill 迁移过来。

## 背景

`Finance_research_tool` 当前有 8 个 skill（analyze-stock / analyze-portfolio / analyze-disclosure / analyze-sentiment / market-review / backtest / strategy-analysis / notebook-research）。`himself65/finance-skills` 仓库有一批我们没覆盖的能力，按用户偏好"结构性 / 供应链重定价 优先于 K 线技术分析"评分后，确定迁移 7 个：

**高价值（3 个）**
- `analyze-valuation` — DCF + 相对估值 + SOTP 三角
- `analyze-earnings` — 财报前瞻 + 复盘合并（按距财报日自动切换）
- `analyze-estimates` — 一致预期 + 分析师修正趋势

**中价值（4 个）**
- `analyze-voice` — KOL × Crowd × News 三层交叉（扩展现有 KOL 系统）
- `analyze-funda` — 美股 SEC EDGAR filings
- `analyze-options` — 期权 payoff 可视化
- `analyze-saas-valuation` — SaaS ARR 倍数压缩

## 设计哲学

### 继承现有契约

所有新 skill 严格继承 `ai_cli/cli.py` 的契约：

- CLI 是 thin shell，调用 `src/agent/tools/*` 纯数据 handler
- handler 不 raise，异常转 `{"error": ...}`
- 单行 JSON 到 stdout，所有 print/log 到 stderr
- 退出码：0 / 1 / 2 / 3 (DEPENDENCY_MISSING)
- **不**调用 LLM，分析由 Claude 写

### 数据 skill vs 方法论 skill

延续 `strategy-analysis` 已有的"方法论 skill"模板：

| 类型 | 范例 | CLI 返回 |
|---|---|---|
| 数据 skill | `analyze-stock` / `analyze-sentiment` | 纯数据切片 |
| 方法论 skill | `strategy-analysis` | rubric + 数据切片，让 Claude 套规则 |

新 skill 中：
- 方法论型：`analyze-valuation` / `analyze-earnings` / `analyze-options` / `analyze-saas-valuation`
- 数据型：`analyze-estimates` / `analyze-funda` / `analyze-voice`

### 与现有 skill 的边界

| 现有 skill | 与新 skill 边界 |
|---|---|
| `analyze-stock` | 已有 PE/PB/ROE — `analyze-valuation` **不替换**，而是**新增 DCF / 同行业相对 / SOTP** 三套口径 |
| `analyze-disclosure` | 拉公告 list — `analyze-earnings` **复用**其财报日期，**新增**业绩内容解读 |
| `analyze-sentiment` | A 股关注度 — `analyze-voice` **正交补充**，不替换 |
| `notebook-research` | A 股财报 PDF 深读 — `analyze-funda` **走美股 SEC**，无重叠 |
| `data_provider/kol/` | KOL 数字日报 — `analyze-voice` **复用 fetcher + 评分**，按 ticker / topic 视角重组 |

## 范围

### In scope
- 7 个新 skill 的 SKILL.md + references/<schema>.md + CLI 子命令 + tool handler
- 必要的新 data provider（SEC EDGAR、crowd fetcher）
- 必要的新 service（valuation、earnings、options payoff）
- 5 个 plugin manifest 注册（`.claude-plugin/` / `.codex-plugin/` / `.cursor-plugin/` / `.opencode/` / `gemini-extension.json`）
- CLI contract test
- requirements / pyproject 增加依赖

### Out of scope (YAGNI)
- ❌ 期权 Greeks 完整定价（只做 payoff 曲线 + break-even）
- ❌ SEC 全文翻译 / 摘要（拿 url 后由 Claude / NotebookLM 处理）
- ❌ 跨账户 KOL 数据合并（每用户一份本地 roster）
- ❌ A 股 SaaS 估值（数据稀缺，SaaS skill 限定美股）
- ❌ 期权策略组合优化（payoff 仅展示给定 strategy 的结果，不做参数搜索）
- ❌ 全自动调度（不引入 cron，留给用户决定调用时机）

## 7 个 skill 的细节

### 1. `analyze-valuation`（高 / 方法论）

**触发问句**："600519 现在估值合理吗"、"AAPL DCF 算出来多少"、"SOTP 拆开看茅台值多少"

**CLI**: `python -m ai_cli valuation-data --code 600519 [--methods dcf,relative,sotp]`

**数据源**:
- 已有 `fundamental_adapter` 的 growth / earnings / ROE / 营收 / 净利 / 经营现金流
- 新增 akshare 行业 PE/PB: `stock_industry_pe_ratio_cninfo`
- 新增 yfinance `info.forwardPE / trailingPE / peg` (美股)

**新文件**:
- `src/services/valuation_service.py` — 三套估值算法
- `src/agent/tools/valuation_tools.py` — handler
- `ai_cli/skills/analyze-valuation/{SKILL.md, references/valuation-schema.md}`

**Bundle 结构**:
```json
{
  "code": "600519",
  "as_of": "2026-05-12",
  "current_price": 1685.0,
  "methods": {
    "dcf": {
      "rubric": "WACC × 5-yr explicit + perpetuity ...",
      "inputs": {"fcf_ttm": 5.2e10, "wacc_default": 0.09, "g_terminal": 0.025},
      "scenarios": {"base": 1820, "bull": 2150, "bear": 1480}
    },
    "relative": {
      "rubric": "vs 同行业 / 同 ROE 段 / 同营收增速段",
      "peer_universe": ["000858", "000568"],
      "current_pe": 28.5, "peer_median_pe": 24.0, "implied_price": 1420,
      "current_pb": 9.2, "peer_median_pb": 5.5, "implied_price_pb": 1010
    },
    "sotp": {
      "rubric": "按主业 / 子公司 / 现金 / 非经分拆估值",
      "segments": [{"name": "白酒主业", "method": "PE", "value": 1.8e12}, ...],
      "info": "数据缺失则返回 info: SOTP not applicable for single-segment"
    }
  }
}
```

**红线**:
- ❌ Claude 直接相信任意一个口径——**三套互相对照才有意义**
- ❌ 港股不做（数据源覆盖差）；只 A 股 + 美股

### 2. `analyze-earnings`（高 / 方法论）

**触发**："茅台下次财报是什么时候 / 这次业绩怎么样"、"AAPL 财报后市场反应"

**CLI**: `python -m ai_cli earnings-data --code 600519 [--mode auto|preview|recap]`

**数据源**:
- `analyze-disclosure` 的财报日期
- `fundamental_adapter` 的 earnings/growth/forecast_summary
- `analyze-estimates` 的一致预期（耦合）

**Auto mode**:
- 距下次财报日 < 14 天 → `preview` 模式
- 上次财报日 < 14 天 → `recap` 模式
- 中间 → 返回 `info: no imminent earnings event`

**新文件**:
- `src/services/earnings_service.py`
- `src/agent/tools/earnings_tools.py`
- skill 文件夹

**Bundle 结构**:
```json
{
  "code": "600519",
  "mode": "preview",
  "next_earnings_date": "2026-04-29",
  "days_until": 5,
  "consensus": {"eps": 18.5, "revenue": 4.2e10, "analyst_count": 32, "delta_30d": "+0.8%"},
  "historical_seasonality": {"q1_yoy_avg_3y": 0.12, "q1_beat_rate_5y": 0.80},
  "rubric": "preview 重点：预期 vs 实际 + 季节性 + 修正方向"
}
```

### 3. `analyze-estimates`（高 / 数据）

**触发**："茅台一致预期是多少 / 分析师最近有没有上调"、"哪只股票最近被研报上调最多"

**CLI**: `python -m ai_cli estimate-data --code 600519`

**数据源**:
- A 股: `stock_profit_forecast_em`、`stock_zh_a_jcfx_em`、`stock_research_report_em`
- 港美股: yfinance `Ticker.recommendations` + `Ticker.eps_revisions`

**新文件**:
- `src/agent/tools/estimate_tools.py`
- skill 文件夹

**Bundle 结构**:
```json
{
  "code": "600519",
  "consensus": {
    "eps_current_fy": 75.2, "eps_next_fy": 86.4,
    "revenue_current_fy": 1.6e11, "revenue_next_fy": 1.78e11,
    "analyst_count": 32, "as_of": "2026-05-10"
  },
  "revisions": {
    "eps_30d_pct": +1.2, "eps_90d_pct": +4.5,
    "upgrades_30d": 5, "downgrades_30d": 1,
    "trend": "up"
  },
  "rating_breakdown": {"strong_buy": 12, "buy": 15, "hold": 5, "sell": 0}
}
```

### 4. `analyze-voice`（中 / 数据 + 交叉）

**触发**："NVDA 我们关注的 KOL 最近怎么说 / 散户和我们 KOL 看法一致吗"

**CLI**: `python -m ai_cli voice-data --ticker NVDA --days 14`

**数据源**:
- **KOL 层**（信号）: 复用 `data_provider/kol/` 全部 fetcher
- **News 层**（事实）: 复用 `src/services/disclosure_fetcher.py` + 走 SearXNG（已有 `search_tools`）
- **Crowd 层**（噪音）: 新增 `data_provider/kol/crowd_fetcher.py`（Reddit + X 公共搜索，**仅限命中供应链关键词**保护信噪比）

**新文件**:
- `data_provider/kol/crowd_fetcher.py`
- `src/agent/tools/voice_tools.py`
- skill 文件夹

**Bundle 结构** (三层 + 交叉判断):
```json
{
  "ticker": "NVDA",
  "days": 14,
  "kol_layer": {
    "by_category": {
      "macro": [{"handle": "jukan05", "date": "2026-05-10", "text": "...", "score": 8}],
      "analyst": [...], "individual": [...]
    },
    "total_mentions": 12, "supply_chain_keyword_hits": ["HBM", "capex"]
  },
  "news_layer": {"items": [...], "total": 7},
  "crowd_layer": {
    "reddit_mentions_24h": 142, "x_mentions_24h": 880,
    "bullish_pct_estimate": 0.62,
    "label": "noise — confirm only, do not use as signal"
  },
  "cross_signals": [
    {"type": "kol_bullish_crowd_bearish", "kol_score": 8, "crowd_pct": 0.32, "flag": "potential_contrarian"},
    {"type": "kol_silent_crowd_loud", "flag": "coverage_gap"}
  ]
}
```

**红线**:
- ❌ Crowd 层永远是验证不是决策——文档明文说
- ❌ 没命中供应链关键词的 crowd 帖子全部丢弃，保护信噪比

### 5. `analyze-funda`（中 / 数据）

**触发**："NVDA 最近的 10-Q 在哪 / AAPL 最近一份 8-K 讲了什么"

**CLI**: `python -m ai_cli funda-data --ticker NVDA [--types 10-K,10-Q,8-K] [--limit 5]`

**数据源**:
- SEC EDGAR API: `https://data.sec.gov/submissions/CIK{cik}.json`
- 免费 + 无限速但要求 User-Agent

**新文件**:
- `data_provider/sec_fetcher.py`
- `src/agent/tools/funda_tools.py`
- skill 文件夹

**Bundle 结构**:
```json
{
  "ticker": "NVDA",
  "cik": "0001045810",
  "filings": [
    {"type": "10-Q", "filed_date": "2026-02-21", "period": "2025-Q4",
     "url": "https://www.sec.gov/Archives/...", "primary_doc": "nvda-...htm"},
    ...
  ],
  "summary": {"by_type": {"10-K": 1, "10-Q": 4, "8-K": 12}}
}
```

**红线**:
- ❌ 不下载 / 不翻译 PDF。给 url，让 Claude 或 NotebookLM 接着处理
- ❌ 仅美股（A 股走 `notebook-research`）

### 6. `analyze-options`（中 / 方法论）

**触发**："AAPL 200 价位 covered call 收益率"、"NVDA 800/900 vertical spread payoff"

**CLI**: `python -m ai_cli options-data --ticker AAPL --strategy covered_call --strike 200 --expiry 2026-06-21`

**支持策略**: `covered_call` / `cash_secured_put` / `vertical_call` / `vertical_put` / `straddle` / `strangle` / `collar` / `iron_condor`

**数据源**:
- 美股: yfinance `Ticker.option_chain(expiry)`
- A 股: akshare `option_finance_board`（50ETF/300ETF期权）

**新文件**:
- `src/services/options_payoff_service.py` — 各策略 payoff 数学
- `src/agent/tools/options_tools.py`
- skill 文件夹

**Bundle 结构**:
```json
{
  "ticker": "AAPL",
  "strategy": "covered_call",
  "params": {"strike": 200, "expiry": "2026-06-21", "underlying_price": 195.5},
  "option_quote": {"bid": 4.5, "ask": 4.7, "iv": 0.28, "delta": 0.45},
  "payoff_curve": [{"underlying": 180, "pnl": -10.8}, ..., {"underlying": 220, "pnl": 9.2}],
  "break_even": 199.4, "max_profit": 9.2, "max_loss": null,
  "annualized_yield_if_called": 0.062,
  "rubric": "covered call 策略要点：收 premium、放弃 > strike 上行..."
}
```

**红线**:
- ❌ 不做 Greeks 全套（payoff 是到期日终值，Greeks 是路径）
- ❌ 不做参数搜索 / 优化（given strategy → 输出，不 search）

### 7. `analyze-saas-valuation`（中 / 方法论）

**触发**："CRM 估值压缩到什么程度了 / SaaS 板块当前 EV/ARR 倍数"

**CLI**: `python -m ai_cli saas-valuation-data --ticker CRM [--peers SNOW,DDOG,NET]`

**数据源**:
- yfinance 财务数据
- 内置 SaaS peer universe（curated list 20-30 只）

**新文件**:
- `src/services/saas_valuation_service.py`
- `src/agent/tools/saas_tools.py`
- skill 文件夹

**Bundle 结构**:
```json
{
  "ticker": "CRM",
  "as_of": "2026-05-12",
  "metrics": {"arr_estimate": 38.5e9, "ev_arr": 7.2, "ev_revenue": 6.8, "rule_of_40": 38},
  "peer_compression": {
    "peer_median_ev_arr_current": 9.5,
    "peer_median_ev_arr_2y_ago": 22.0,
    "compression_pct": -56.8,
    "target_position": "below median, 25th percentile"
  },
  "rubric": "EV/ARR 压缩历史 + Rule of 40 + RPO 增速三角"
}
```

**红线**:
- ❌ 仅美股 SaaS（A 股 SaaS 数据稀疏）
- ❌ peer universe 固化 — 不做自动行业归类

## 分阶段交付

### 阶段 1：高价值核心（互相耦合，一起做）
- `analyze-estimates` — 基础，提供 consensus 给 earnings/valuation
- `analyze-earnings` — 依赖 estimates
- `analyze-valuation` — 部分依赖 estimates 的 forward EPS

### 阶段 2：声音 + 美股
- `analyze-voice` — 独立子系统 + 交叉 KOL
- `analyze-funda` — SEC，独立

### 阶段 3：专题工具
- `analyze-options` — 期权数学相对独立
- `analyze-saas-valuation` — 最 niche

## 跨 skill 共享改造

### CLI 层
- 每个新 skill 加一个 subcommand parser，复用 `_safe_call` / `_emit` / `_now_iso`
- 不修改现有任何 subcommand

### 文件清单（增量统计）
| 类型 | 数量 |
|---|---|
| 新 SKILL.md | 7 |
| 新 references/*.md | 7 |
| 新 tool handler (`src/agent/tools/*_tools.py`) | 7 |
| 新 service (`src/services/*_service.py`) | 3 (valuation / earnings / options_payoff / saas_valuation) |
| 新 data provider | 2 (sec_fetcher / kol/crowd_fetcher) |
| CLI 修改 | 7 个新 subcommand |
| Plugin manifest 修改 | 5 个 manifest 文件 |
| 新测试 | 7 个 CLI contract test case |

总计：约 35-40 个新文件 + 12-15 个修改。

## 测试策略

### 单元测试
每个 service 写 service-level 数学测试（valuation DCF、options payoff、SaaS rule-of-40）。

### CLI contract 测试
模仿 `ai_cli/tests/test_cli_contract.py` 模板：mock handler，断言 stdout 一行 JSON、stderr 隔离、退出码、`{"error": ...}` 不爆栈。

### 集成测试（可选）
跑一次真实 API（akshare/yfinance/SEC），断言 schema 字段存在。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| akshare 行业 PE/PB 接口不稳 | 多 endpoint 候选 + capability probing（复用 fundamental_adapter 模式） |
| SEC EDGAR User-Agent 要求 | 配置 `SEC_USER_AGENT` 环境变量，缺失时 error 提示 |
| Reddit/X 公共搜索可能要 key | 优先用 RSS 入口或公开 search endpoint；走 SearXNG fallback |
| 期权链数据稀缺 / 流动性差 | bundle 加 `liquidity_warning` 标记 OI/volume 低的链 |
| Crowd 层信噪比拖累整体可信度 | 默认仅保留命中供应链关键词的帖子；SKILL.md 明文红线 |
| 7 个 skill 一次性 review 压力大 | 分阶段交付，每阶段独立 PR |

## 验收标准

每个 skill 落地后必须：
1. `python ai_cli/skills/_validate.py` 通过
2. `python -m ai_cli <new-subcommand> --help` 返回非空
3. CLI contract test 通过
4. SKILL.md 完整：触发问句、CLI 调用、退出码、bundle 结构、红线
5. 至少一个 manifest（claude-plugin）注册

## 实现顺序建议

1. ✅ 调研 → 写 design（本文）
2. ⏸ **用户审稿点** ← 这里
3. 阶段 1：estimates → earnings → valuation
4. 阶段 1 完成后再开 PR；通过后进阶段 2
5. 阶段 2：voice → funda（可并行）
6. 阶段 3：options → saas（可并行）

---

**待用户确认**：
- (a) 整体设计是否合理
- (b) 三阶段顺序是否同意（或想调整：比如优先做 voice 因为 KOL 数据已经在）
- (c) 哪些 skill 想暂时缓做（options / saas-valuation 是 niche，可砍）
