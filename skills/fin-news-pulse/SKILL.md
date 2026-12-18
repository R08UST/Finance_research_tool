---
name: fin-news-pulse
description: 单只股票异动 / 新闻脉冲归因 skill（单 Agent + 一次 `scripts/fin bundle --profile pulse --codes <code> --detail evidence`）。用于「今天为什么大涨大跌 / 异动归因 / 消息面脉冲 / 是不是基本面变了」这类单票日内或近 1-3 日异动分析。必须先用 z-score 对比 60 日波动率判断是否真异动（禁止硬编码 ±5%）、先用 benchmark 槽位剥离大盘/板块 beta、保留事件时间线（绝不用盘后新闻解释盘中走势），并输出四分类：基本面价值事件 / 情绪或技术波动 / 混合事件 / 真因不明；若判为基本面价值事件或混合事件，必须显式转交 fin-thesis-guardian 核对假设 ID。不要用于日常规则盯盘（用 fin-thesis-guardian）、全面深度研究（用 fin-valuation/fin-stock deep）、只问现价快照（用 fin-guide）或组合盈亏（用 fin-portfolio）。
---

# fin-news-pulse · 单票异动 / 新闻脉冲归因

**架构**：一个 Agent 只跑**一次** `bundle --profile pulse`，自己做归因。**禁止**为了「快」启动 4 个后台子 Agent 并行抓取，也**禁止**写爬虫/循环抓新闻（反爬与成本问题，见 issue #58）。CLI 返回原始数据，判断由你完成。

## 何时调用（正反互斥）

**正向**：
- 「601689 今天为什么异动 / 大涨/大跌归因 / 是不是机器人订单消息刺激的？」
- 单只股票近 1–3 日出现异常波动，需要判断是**基本面价值事件**还是**情绪/技术波动**

**不要（改用别的 skill）**：
- 每日固定规则盯盘 / 触发档 / 假设复核 → `fin-thesis-guardian`
- 全面深研 / 估值 / 财报 → `fin-valuation` / `fin-earnings` / `fin-stock`
- 只问现价、涨跌多少 → `fin-guide` → `bundle --profile snapshot`
- 组合层面风险 / 持仓盈亏 → `fin-portfolio`

## 调用方式（单 Agent · 单次取数）

```bash
scripts/fin bundle --profile pulse --codes <code> --detail evidence
```

`pulse` profile 槽位：`quote` + `history`（65d）+ `trend` + `capital_flow` + `chip` + `disclosure`（14d）+ `sentiment` + `voice` + `benchmark`。
**不要**再并行调用额外抓数脚本或子 Agent；缺什么就按 `slot_meta` / `sufficiency` 如实标注。

## 归因流程（严格按顺序）

### 1. 先剥离大盘 / 板块 β（benchmark 槽位）
- 从 `benchmark` 槽位读对应市场指数/板块涨跌（A 股默认 cn，美股 us）。
- 计算超额收益：`excess_return = stock_return - benchmark_return`（若有多日/板块数据，可简单用同周期指数收益或按 β 扣减；写明用的基准与窗口）。
- **`benchmark` 缺失或失败 → 不能归因，结论必须标 `UNKNOWN` / 数据缺口**，不得凭空说「跑赢/跑输大盘」。
- 只有剥离 β 后仍有显著残差，才进入异动触发判断。

### 2. z-score 异动判定（禁止硬编码 ±5%）
- 用 `history` 的 60 个交易日日收益率（至少 40 个；不足则标数据不足）计算 `mean_60` 与 `std_60`。
- 当日收益率 `r_t`（或区间累计收益）的 z 分数：`z = (r_t - mean_60) / std_60`。
- 判定阈值：`|z| >= 2.0` 视为统计显著异动（可在报告中注明阈值）；**不得**用「涨跌幅 >= ±5%」这种硬编码阈值替代波动率调整。
- 若 `|z| < 2` 且超额收益不显著 → 结论倾向「无显著异动」，不要硬找新闻故事。

### 3. 事件时间线（时间戳纪律）
- 汇总 `disclosure`（14d 公告）、`voice` / `news` / `sentiment` 中与异动相关的事件，逐条列出：**事件日期/时间（含时区）→ 处于盘前 / 盘中 / 盘后 → 对应当日走势位置**。
- **绝不能用盘后或次日才发布的新闻解释盘中/当日走势**；时间不明的事件标 `时间不明（不能作为当日归因）`。
- 公告标题若命中关键词（订单/定点/减持/澄清/否认等）→ 只能标 `PENDING_VERIFY`，不能凭标题确认基本面；尤其「澄清/否认/传闻」类必须核查正文。

### 4. 四分类（必须四选一）
- **基本面价值事件**：有可核实的公告/财报/订单/监管事件，且时间线吻合、超额收益显著，事件改变盈利或风险假设。
- **情绪或技术波动**：无实质基本面事件，伴随情绪/资金流/技术位/板块联动，或是超买超卖/筹码/量能驱动。
- **混合事件**：实质事件 + 情绪/技术放大（需分别说明事实部分与情绪放大比例/证据）。
- **真因不明**：数据缺失、时间线对不上、或证据矛盾；**如实说不知道**，列出缺哪些数据，用 `slot_meta` 证据说明。

### 5. 与 fin-thesis-guardian 衔接（强制路由）
- 若分类为 **基本面价值事件** 或 **混合事件**：必须在结论中明确写出「→ 转交 `fin-thesis-guardian`」，并指出需要核对 `watchlist/rules/<code>_<name>.yaml` 中哪个假设 ID（H1/H2…）、对应红线、是否触发 `PENDING_VERIFY` 或 `TRIGGERED`。
- 不得在 `fin-news-pulse` 内擅自改写假设状态或确认订单；假设/论文变更由 `fin-thesis-guardian` 按规则处理。
- 若分类为情绪/技术波动或真因不明，也给一句后续观察条件即可。

## 数据纪律与输出模板

- 关键数字（涨跌幅、超额、z 值、市值/PE 等）写进报告前如需计算/验算，可用 `fin-verify`；`{"error": ...}` 槽位必须如实披露，不得把缺数据当「无风险/无事件」。
- 输出建议结构：① 异动事实（收益、基准、超额、z-score）② 时间线表 ③ 证据链 ④ 四分类结论 ⑤ 置信度 A/B/C 与数据缺口 ⑥ 如需转 `fin-thesis-guardian` 的假设 ID 清单。技术参考，非投资建议。

## 负面触发（不要用本 skill）

- 用户只要快照报价 → `fin-guide` / `bundle --profile snapshot`
- 需要完整估值/财报预测 → `fin-valuation` / `fin-earnings`
- 每日固定规则检查 → `fin-thesis-guardian` / `run_watch_rule.py`
- 需要计算组合盈亏/集中度 → `fin-portfolio`
- 要求深度产业链研究或长期论文 → `fin-stock` deep / `fin-thesis-guardian`
