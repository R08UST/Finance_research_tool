---
name: analyze-stock
description: 分析 A 股 / 港股 / 美股的个股、ETF、开放式基金。当用户询问某只标的的走势、买卖建议、买卖点位、能不能买卖、加减仓、基金持仓 / 经理 / 收益、流动性 / 换手 / 冲击成本、ETF 溢价折价 / 跟踪误差 / NAV 时调用，支持单只或批量混合。也支持 `--correlation` 计算与 沪深300 / 中证500 / 上证（美股 SPY/QQQ）的滚动相关性、beta、下行 beta、年化波动、最大回撤。CLI 只拉原始数据，分析与战术建议由调用方（Claude）基于数据自行写出，**不需要 LLM_API_KEY**。不要用于大盘整体行情（那个用 market-review）。
---

# 个股 / ETF / 基金 分析

**架构说明**：本 skill 是**数据层 skill**。Python CLI 只拉原始数据，**分析与建议由你（Claude）基于数据写出**。这意味着：

- 不依赖项目侧的 `LLM_API_KEY`
- 你看到的数据是客观指标，不是别的 LLM 的二手结论
- 你需要在回复里**亲自做技术分析**，而不是复述 JSON 字段

## 何时调用

**正向**：
- 「帮我分析下 600519」/「茅台现在能买吗」
- 「看看 hk00700 和 AAPL」
- 「分析 510300 沪深300ETF」
- 「519066 这只基金怎么样」/「110011 是张坤管的对吧，最近表现」
- 「我自选股 + 基金 怎么样」（先 `cat .env | grep STOCK_LIST` 拿代码再调）

**不要**：
- 大盘综述、市场情绪 → `market-review`
- 历史报告查询 → `sqlite3 data/stock_analysis.db ...`

## 调用方式

**先解析 Python 解释器**：仓库根目录有 `.venv/` 时**必须**走项目 venv，**不要**直接 `python -m ai_cli`——多数环境（WSL、新装 macOS、CI）`python` 命令不存在或系统 `python3` 没装 `pandas` / `newspaper`，一跑就 `ModuleNotFoundError`。

```bash
# 解析一次, 后续命令统一用 $PY
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 个股 / ETF / 基金 同一命令
$PY -m ai_cli stock-data --codes 600519,510300,519066,AAPL

# 跳新闻（SearXNG 限流时建议加）
$PY -m ai_cli stock-data --codes 600519 --no-news

# 调整 K 线 / NAV 回看天数（默认 60）
$PY -m ai_cli stock-data --codes 519066 --days 252

# 深度调研（机构/风险/公告/业绩 等 6 维度，慢约 30s）
$PY -m ai_cli stock-data --codes 600519 --intel

# 加 correlation slot（与基准的滚动相关性 / beta / 下行 beta）
$PY -m ai_cli stock-data --codes 600519 --correlation
```

预计耗时：单标的 5–15 秒；带新闻 +5–20 秒；带 `--intel` +30 秒。

`--intel` **仅在用户明确说「深度分析 / 详细调研 / 多维度看一下」时使用**，普通问询不要默认开。

## 退出码

- `0` 至少一只成功
- `1` 全部失败
- `2` 参数错误
- `3` 项目依赖缺失。**先确认是不是误用了系统 `python3`**——按上面的 `$PY` 解析走 `.venv/bin/python` 通常就好；确无 venv 再 `pip install -r requirements.txt`

## 输出 / Bundle 形态

stdout 是单行 JSON。每个 result 带 `kind` 字段（`stock` / `etf` / `fund`），**先看 kind 再读字段**——三种 kind 的字段集不同。

完整 schema 见 [`references/bundle-schema.md`](references/bundle-schema.md)。

速查：

| kind | 关键字段 |
|---|---|
| `stock` | `quote` / `history` / `trend` / `volume` / `pattern` / `info` / `chip` / `capital_flow` / **`liquidity`** / `news` (可选 `correlation` / `intel`) |
| `etf` | 同 stock，但 `info.pe/pb/板块` 通常空，`chip`/`capital_flow` 多半 error；**额外** `nav` / `premium` / `tracking_error` / `share_flow` |
| `fund` | **`info` / `nav` / `holdings`**，**没有** quote/history/trend 等 OHLCV 字段 |

新增 slot 简介：

- **`liquidity`** (默认开)：20/60d 平均成交额、换手率代理、Amihud 流动性指标、近 30 天放量/缩量天数、单日冲击成本估计。**字段都基于 OHLCV 算的**，不调外部接口。
- **`correlation`** (`--correlation` 才开)：vs 沪深300 / 中证500 / 上证（美股走 SPY / QQQ）的全样本相关、滚动 20/60 日相关、beta、下行 beta、年化波动、最大回撤。多 2–3 次基准 K 线抓取。
- **ETF 专属**：
  - `nav.{nav, iopv, discount_rate_pct, nav_history}`
  - `premium.{price, iopv, premium_pct}` （>0 = 溢价；<0 = 折价）
  - `tracking_error.{tracking_error_annualized, benchmark}` （年化跟踪误差，常见 ETF 内置基准猜测，如 510300→000300）
  - `share_flow.{latest_shares, share_change_window}` （30 天份额变化，正值代表净申购）

每个 slot 都可能是 `{"error": "..."}`，bundle 整体仍会发出。

## 你（Claude）的工作

收到 bundle 后**先看 kind**，再产出有判断力的人话分析（不要复述 JSON）。

### 对 `stock` / `etf`
1. 一句话定调：综合 trend / signal_score / volume / pattern
2. 技术面：MA 排列、量价关系、MACD/RSI、支撑压力位
3. 形态信号：`pattern.patterns` 反转 / 持续
4. 基本面 + 题材（仅 stock）：PE/PB、`info.belong_boards`
5. 资金面：`capital_flow`、量比、换手
6. **流动性**（`liquidity`）：日均成交额够不够你的仓位？冲击成本是否过高？换手率代理是否处于异常区间（>1.5 = 放量，<0.5 = 缩量）？大资金看 `avg_amount_60d`，散户日内交易看 `impact_cost_bp_estimate`。
7. **相关性**（如调了 `--correlation`）：rolling 相关在升 = 系统性 beta 主导；在降 = 个股 alpha 主导。`downside_beta` > beta 说明下跌时跟跌更狠（差信号）；< beta 是好信号。
8. 新闻催化（如调了 news）
9. 战术建议：基于 `trend.support_levels` / `resistance_levels` 给买点 / 止损 — 明确"技术参考"
10. 风险点

### 对 ETF 还要看
- `premium.premium_pct`：超过 ±2% 是显著溢价/折价（场内 vs 场外有套利空间，但散户大概率被坑）；跨境 ETF（513100 / 513500）经常 1–3% 溢价是常态，看是否在历史区间
- `tracking_error.tracking_error_annualized`：宽基 ETF 通常 < 0.5%；高 1% 以上要警惕基金管理质量
- `share_flow.share_change_window`：30 天份额下降明显 = 资金在赎回；持续上升 = 净申购（题材 ETF 这个比成交额更说明热度）
- `nav.discount_rate_pct`：场内价 vs 实时估值差（正常 < 0.5%；> 1% 警惕流动性不足）

### 对 `fund`
1. 一句话定调：从 `nav.returns_pct` 的 1m/3m/6m/1y 综合判断
2. 基金画像：`info.type` + `scale` + `manager` + `company`+ `inception_date` —— **张坤、谢治宇、刘格菘等知名基金经理要点出来**
3. 业绩：`nav.returns_pct` 各周期收益，对照 `info.benchmark`
4. 持仓画像 ⭐：`holdings.top_holdings` 看行业集中度、`top_holdings_weight_total_pct`（越高越极端）
5. 投资策略：`info.strategy` / `info.objective`
6. 风险：规模过小（清盘）/ 过大（船大难调头）/ 集中度过高 / 经理任职太短

### 通用红线
- ❌ 把 JSON 直接转给用户
- ❌ 在 `error` 字段上硬编结论（数据缺失老实告知）
- ❌ 对 fund 套用 MA/MACD/RSI（开放式基金没有 OHLCV）
- ❌ 对 ETF 苛求估值 / 板块归属（多半空）
- ❌ 把 `signal_score` 当"分数高就是涨"机械翻译

## 常见组合

> 下面命令默认 `$PY` 已按「调用方式」一节解析过；首次执行先跑那一行的 `PY=...`。

```bash
# 自选股 + 自选基金 一次过
codes=$(grep '^STOCK_LIST=' .env | cut -d= -f2 | tr -d '"')
$PY -m ai_cli stock-data --codes "$codes" --no-news

# 只看技术面
$PY -m ai_cli stock-data --codes 600519 --no-news | jq '.results[0].trend'

# 看基金近一年走势
$PY -m ai_cli stock-data --codes 519066 --days 252 | jq '.results[0].nav.returns_pct'
```
