---
name: fin-valuation
description: 估值方法论 skill，合并三套通用口径（DCF 两段 + 相对估值 + SOTP）与美股 SaaS 估值压缩（EV/ARR + Rule of 40 + peer 百分位）。当用户问「估值合理吗 / DCF 算出来值多少 / 同行业 PE 多少 / 现在贵不贵 / 折价多少 / 合理价位」或「CRM 估值压缩到什么程度 / SaaS 板块 EV/ARR / Rule of 40 多少 / 同业百分位」时调用。CLI 给 rubric + scenarios + 数据切片，**最终结论由 Claude 写**，单一口径不能直接当结论。**不要**用于拉行情/买卖点（→ fin-stock）、分析师一致预期（→ fin-estimates）、财报复盘（→ fin-earnings）；A 股 / 港股 SaaS 与非 SaaS 标的不要套 saas-valuation。**不需要 LLM_API_KEY**。
---

# 估值 / Valuation（通用 + 美股 SaaS）

**架构说明**：本 skill 是**方法论 skill**。CLI 只拉 FCF / PE / PB / shares 或 yfinance target+peer 数据并算数学，给 rubric + scenarios；**Claude 必须多口径对照读**。完整 JSON schema 见 [`references/valuation-schema.md`](references/valuation-schema.md) 与 [`references/saas-valuation-schema.md`](references/saas-valuation-schema.md)。

## 何时调用（正反互斥）

**正向（通用估值）**：
- 「茅台现在估值合理吗」/「DCF 算出来值多少」/「AAPL 比同行业贵多少」/「forward PE 多少」
- 「SOTP 拆开某集团值多少」（多业务；单业务会返回 info）

**正向（美股 SaaS）**：
- 「CRM 估值压缩多少了」/「SaaS 板块当前 EV/ARR 倍数」/「Snowflake 在同业里贵不贵」/「DDOG 估值百分位 / Rule of 40」

**不要**：
- 买卖点位 / 技术面 → `fin-stock`；当前价格快照 → `scripts/fin bundle --profile snapshot`
- 分析师一致预期 / 目标价修正 → `fin-estimates`；财报前瞻/复盘 → `fin-earnings`
- 市值/PE 单点精确验算 → `fin-verify`（本 skill 给估值区间，不给买卖点）
- 非 SaaS 美股不用 saas-valuation（走通用相对估值）；A 股/港股 SaaS 不支持 saas-valuation（数据稀疏）

## 调用方式

```bash
# 通用三套口径（默认 dcf,relative,sotp）
scripts/fin valuation-data --code 600519
scripts/fin valuation-data --code AAPL --methods dcf
scripts/fin valuation-data --code NVDA --methods relative

# 美股 SaaS 估值压缩（默认 24 只内置 peer 池；自定义 --peers）
scripts/fin saas-valuation-data --ticker CRM
scripts/fin saas-valuation-data --ticker SNOW --peers DDOG,NET,MDB,CRWD
```

退出码：`0` 成功（部分 method 为 info 仍算 0）；`1` handler 报错；`2` 参数错误；`3` 依赖缺失（yfinance 等）。

### SaaS 高体积 + 慢（20–40 KB / 30–60s）

| 场景 | 模式 |
|---|---|
| 默认 24 只 peer / 批量对比 / 主 context 已叠 2+ skill | **subagent 调用**（推荐默认） |
| 自定义 peer ≤5 只且用户在追问 | 主 context 直接调 |

subagent 提示词要点：跑 `scripts/fin saas-valuation-data --ticker <TICKER>`，用 ≤800 字报告 ① target 指标（ev_arr / revenue_ttm / revenue_growth_pct / fcf_margin_pct / operating_margin_pct / rule_of_40）② peer_count、median/p25/p75 EV/ARR、target_percentile、target_vs_median_pct ③ 四象限判断 ④ peer_universe_used 数量（<10 标「样本偏少，慎用百分位」）⑤ 一句最终判断 + caveats；**不要回原始 JSON**。

## 你（Claude）的工作

### 通用三套口径
1. **DCF 看范围不看点**：base 是默认假设，bear/bull 是边界。bear 与 bull `per_share` 差 >50% 是常态，**不要单独引用 base**。base 与 bear/bull 都低于/高于现价才有方向含义。
2. **输入敏感度**：DCF 对 WACC / growth_5y 极度敏感。可用 `fin-estimates` 的 next_fy EPS 增速校准 g_5y（8–15% 比默认 8% 更合理时在评论标注）；A 股小盘/高风险可手动 11–13% WACC。
3. **DCF 不适用**：金融股（用 ROE×BV）、强周期、亏损成长股（FCF 为负）、A 股 ST/微盘/主营巨变。
4. **相对估值**：`pe_premium_pct > +30%` 显著溢价（看 ROE/增速是否远高同行）；`-20%~+30%` 合理区间；`<-20%` 显著折价（查治理/周期/模式）。A 股行业 PE 中位是证监会行业整体口径（粗口径方向参考，不是严格同业池）；美股用 forwardPE 不用 trailing。
5. **SOTP**：默认返回 info（不自动拆）。多业务集团 / 含上市子公司 / 即将分拆才真正有用；需手工给 segments 或告知用户需手工建模。
6. **三套对照**：DCF 中位 vs 相对估值 implied price 接近 → 共识强；差距 >30% → 至少一套假设有问题；都比现价高很多 → 安全边际，都低 → 警惕。
7. 港股数据稀疏时 `dcf.scenarios.base.per_share` 常缺值，老实说明。

### 美股 SaaS 估值压缩
- **EV/ARR vs 中位**：`target_vs_median_pct > +30%` 显著溢价；`+10%~+30%` 中位上方（质量溢价）；`-10%~+10%` 大盘（反映共识）；`-30%~-10%` 折价（增长降速/盈利/治理担忧）；`<-30%` 显著折价（区分价值陷阱 vs 市场误判）。
- **Rule of 40**（`revenue_growth_pct + fcf_margin_pct`）：`>40` 健康；`30–40` 合格；`20–30` 警示；`<20` 不达标。若 FCF margin 为 null，用 `operating_margin_pct` 重算（metrics 里有）。
- **四象限**：EV/ARR 高 + Rule40 >40 = 贵但合理；高 + <30 = 危险；低 + >40 = 价值机会；低 + <30 = 价值陷阱。
- **Peer compression**：当前 peer median 是横截面快照；历史 compression 本 skill 不自动算（不存历史 peer 数据），可让用户多次保存或用 `fin-stock --days 720` 看 target 自身估值带（注意那是 PE 不是 EV/ARR）。
- ARR 用 revenue_ttm 代理（pragmatic proxy，非真正 ARR）；peer 池是 SaaS 但不区分基础设施 vs 应用 SaaS；不能算 NRR / Magic Number（yfinance 无字段）；24 只顺序拉慢则 1 分钟，多次调用先给用户预期。

### 终值倍数与三维翻转（`fin-verify --mode terminal-value`）
- 永续终值 `PE_exit = (1 - g/ROIC) / (r - g)`：`g/ROIC` 是再投资率，`1 - g/ROIC` 是派息率，`r-g` 是年金分母。核心比值用 Decimal 算；`r<=g` / `ROIC<=0` / `g>=ROIC` / `r<=0` 会显式 `ok=false` + `model_invalid_reason`，不返回负 PE。
- 传入 `--mcap` 与 `--terminal-profit` 可算隐含 10 年 IRR（价格复利；`--payout-ratio` 按简化加总口径计入分红，未做再投资复利）。三维 `flip` 对 ROIC / g / r 各 ±delta 扰动，`--target-irr`（默认 `r`）判断哪个维度翻转结论。
- **纪律**：`r` 与 `g` 必须同币种口径；`r-g < 5pct` 时终值 PE 对 g 极度敏感只能当体检不能当结论；抽样离散风险（退市/断供/监管）应放情景/尾部档，不要只靠抬高 r 处理。`roic_judgment_warning` 必须向用户转述：稳态 ROIC（尤其周期/制造业）是主观判断值，公式不替代商业判断；最终结论仍由你多口径交叉后给出。

### 红线
- ❌ 单独引用 DCF base 当结论；把估值区间当买卖点
- ❌ 忽略口径限制（A 股行业 PE 中位粗口径；港股稀疏；peer 池非严格匹配；peer_count<10 慎用百分位）
- ❌ 非 SaaS 套 saas-valuation；A 股/港股套 saas-valuation
- ❌ 用本 skill 算 NRR / Magic Number 或触发新回测；`--intel` 仅在用户明确要深度调研时用
