---
name: fin-deep-research
description: 深度对抗研报 skill（数据层，无需 LLM_API_KEY）：单次 `bundle --profile deep` 落盘共享数据，四职能分工（产业链咽喉与商业本质 / 竞争格局护城河与管理层兑现 / 财务质量与估值三维终值敏感性 / 空头证伪 Hard Gate）按「业务→现价反向估值→持仓与旧论文」三阶段反锚定披露，强制输出 Kill Criteria 与「争议—多方依据—空方依据—未来可验证证据」分歧表，落盘前过 `verify-data --mode audit-report` 承重数字闸门（FAIL 不准出）。用于「深度研究 / 对抗研报 / 完整投研报告 / 建仓前尽调 / 多空辩论」；不要用于简单问价（fin-guide → snapshot）、每日盯盘或假设复核（fin-thesis-guardian）、单票异动归因（fin-news-pulse）、快速 6 闸门初筛（fin-quick-screen）或纯数字验算（fin-verify）。
---

# fin-deep-research · 深度对抗研报

**定位**：数据层投研编排。CLI 只拉数据 / 跑规则，结论由你（Agent）写；**不需要** `LLM_API_KEY`。
**去人设**：四个职能是分析维度，不套用任何名人角色扮演，也不做 1/4 多数投票；空头证伪是 **Hard Gate（准出条件）**。

## 何时调用（正反互斥）

**正向**：用户要完整深度研报 / 对抗性尽调 / 建仓前多空辩论 / 系统梳理一家公司 3–5 年逻辑。
**不要**：简单问价 → `fin-guide`（`bundle --profile snapshot` 即停）；每日盯盘 / 红线 / 假设复核 → `fin-thesis-guardian`；单日异动 → `fin-news-pulse`；10 分钟初筛 → `fin-quick-screen`；只算数字 → `fin-verify`。

## 铁律 1：单次拉数，共享 bundle（防 4 倍反爬 / 子 Agent 静默失败）

先由主流程执行**一次**复合取数并把 `full` bundle 落盘：

```bash
scripts/fin bundle --profile deep --codes <code> --detail full \
  --out research_reports/<code_name>/bundle_<YYYYMMDD>.json
```

- 后续所有职能视角（单 Agent 分职能推演或并行子 Agent）**只读该本地 bundle 文件**，不得重复打外部数据源。
- 若由单个 Agent 模拟四职能，报告头必须标注「**单会话四职能推演**」。
- 若用后台子 Agent：先确认其工具/联网权限已放行；没有权限就不要起后台 Agent，改为主流程单会话推演，避免子 Agent 退化成凭训练知识编造。
- 补充数据缺口才按需调用 `scripts/fin twstock-data --code 2330 --action revenue`（台股月营收领先指标）、`scripts/fin disclosure-data`、`scripts/fin quality-screen-data` 等；每个缺口记录来源与 observed_at。

## 铁律 2：分阶段反锚定披露（严格按顺序，未完成前一阶段不得读下一阶段）

- **Stage 1 · 业务 / 产业链 / 历史财务**：只读 bundle 的财报、业务与产业链信息，**不看现价、市值、持仓成本、旧研报结论**。先写商业质量判断与信息置信 A/B/C（A 充裕 / B 推算 / C 稀缺；C 级写清数据缺口，不勉强填表）。
- **Stage 2 · 现价 / 市值 / 市场预期**：再读 quote、估值、一致预期。做**反向估值**：当前价格隐含的出货量 / 单价 / 利润率 / 增速是多少？是否突破行业产能上限或历史峰值？用 `scripts/fin verify-data --mode terminal-value --roic <小数> --g <小数> --r <小数> --mcap <市值> --terminal-profit <终值利润>` 做 ROIC / g / r 三维 ±delta 翻转测试（稳态 ROIC 是主观判断值，必须披露假设）；关键数字过 `fin-verify`。
- **Stage 3 · 用户持仓成本与历史论文**：**最后**才读用户成本、持仓与 `watchlist/rules/` 旧论文（如存在）。检查锚定偏见（因为成本/旧观点而找理由）与论文漂移（用 `fin-thesis-guardian` 口径：事实变化 vs 估值变化 vs 措辞自我欺骗）。旧论文只能作对照，不能当证据来源。

## 四职能分工（并行推演或单会话分步；输出保留各自证据链接）

1. **产业链咽喉与商业本质**：公司在产业链哪一层？谁掌握定价权？结合本仓供应链框架，并追问「**瓶颈消失时谁失去定价权**」：替代路线、客户自研、产能释放、技术切换分别会削弱哪一环？瓶口是真实物理约束还是叙事？
2. **竞争格局、护城河与管理层兑现记录**：份额、客户认证、成本曲线、护城河来源（转换成本 / 规模 / 专利 / 牌照）；管理层过去 3–5 年承诺 vs 实际兑现（资本配置、增发稀释、并购、回购）。
3. **财务质量与估值敏感性**：用 `fin-quality` 的 7 条去劣指标与 A/B/C 置信分级看财务质量；`fin-valuation` 多口径估值（DCF / 相对 / SOTP，美股 SaaS 走 saas-valuation）；`verify-data --mode terminal-value` 三维翻转；所有承重数字用 `fin-verify` 精确验算 / 多源交叉。识别周期高点 ROIC、一次性收益、营运资本与自由现金流口径陷阱。
4. **空头证伪门禁（Hard Gate）**：专门找推翻多头逻辑的证据（反方不是摆设，也不是 1/4 投票）。**必须写出具体、可观测的 Kill Criteria**：指标 / 阈值 / 时间窗 / 数据源（例：连续两季执行器收入 < X 万元；毛利率跌破 Y%；客户取消定点公告；月营收同比连续 3 个月转负）。任何一条 Kill Criteria 触发或无法被数据反驳 → **不得给出看多结论**（降级为观察 / AVOID / NO-GO），并明示触发了哪条。

## 强制产出物与准出门禁

- 报告落盘至独立目录：`research_reports/<code_name>/deep-research-<YYYYMMDD>.md`；**不混入** `watchlist/reports/` 的每日盯盘日志。
- 报告头必含：代码/名称/日期/data cutoff、信息置信 A/B/C、数据缺口声明、bundle 路径；单会话模式注明「单会话四职能推演」。
- 正文必含：Stage 1 商业质量结论 → Stage 2 反向估值与三维翻转表 → Stage 3 锚定/漂移检查 → 四职能证据与分歧 → 空头 Hard Gate（Kill Criteria 表）→ 多空双方最强论据 → 结论与置信度。
- **末尾强制附分歧表**（最后一列可直接转入 `watchlist/rules/` 新假设）：

| 争议 | 多方依据 | 空方依据 | 未来可验证证据 |
|---|---|---|---|

- 落盘前**强制运行报告数字审计闸门**：
  1. `scripts/fin verify-data --mode audit-report --audit-action extract --report research_reports/<code_name>/deep-research-<YYYYMMDD>.md`
  2. 逐条核对 / 验算承重数字（100% 必查；来源可回原始财报/公告），把结果补上 `verified` / `deviation_pct` / `calculated` 后保存为 JSON。
  3. `scripts/fin verify-data --mode audit-report --audit-action verdict --results @audited.json`
  - `FAIL` **不准出报告**（修正或回原始财报核对后重跑）；`REVIEW` 必须在正文列出差异原因；承重数字（股本/市值/营收/净利/EPS/PE/目标价/止损/生死线等）100% 审计。
- 若用户随后要把分歧表转成盯盘规则，交给 `fin-thesis-guardian`（缺失基线先建 v1，不编造历史），涉及全仓影响再按需引用 `fin-portfolio`。
