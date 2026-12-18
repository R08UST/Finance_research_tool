---
name: fin-verify
description: 精确十进制验算 + 财务造假烟雾测试 + 报告数字审计 + 终值三维翻转 skill。七种模式：① market-cap 验算市值=股价×总股本 vs 报告市值；② valuation 从每股原始数据反推 PE/PB/ROE/P-FCF/股息率/PS；③ cross-validate 多源交叉验证（超容差报警）；④ benford Benford 首位数字分布检测（≥50 样本）；⑤ three-scenario 三情景目标价；⑥ audit-report 从 Markdown 抽取财务数字（承重数字 100% 必查 + 一般数字 15% 可复现抽样）并按 PASS/REVIEW/FAIL 出闸门结论；⑦ terminal-value 永续终值 PE 与 ROIC/g/r 三维敏感性翻转（小数口径，非法边界显式报错）。需要写下市值/估值/目标价数字、对财务数据起疑、写终值假设、或报告数字审计时调用。**不需要 LLM_API_KEY**。不用于拉原始数据、完整 DCF 估值或非数字叙事校对。
---

# 数据严谨性验证 / Financial Rigor

**架构说明**：本 skill 是**校验 skill**——不拉行情，只对你手里已有的数字做精确验算和一致性检查。源自 xbtlin/ai-berkshire 的 `financial_rigor.py`，改写为本仓 JSON 契约（返回 dict 而非打印）。

核心价值：一个结论该建立在**审计过的数字**上。LLM 直接心算市值/PE/目标价会漂——浮点误差、港币/人民币单位混淆、用了过期股本。这里用 28 位 `Decimal` 银行家舍入把每一步算死，并对偏差报警。

## 何时调用

**正向**：
- 准备在报告里写「市值 X 亿」「PE 21.7x」「目标价 893」前 → 先 verify 一遍
- 多个来源（年报/Yahoo/雪球）给的营收/净利对不上 → `cross-validate` 看谁是离群值
- 对一家公司的财报数据起疑、想做造假烟雾测试 → `benford`（需 ≥50 个数）
- 写 bear/base/bull 目标价 → `three-scenario` 精确复利，可审计复现
- 写完投研报告 / 盯盘报告，需要数字审计闸门 → `audit-report`：先 `extract` 抽数（承重数字 100% 检查，一般数字 15% 可复现随机抽样），逐条验算后用 `verdict` 汇总 PASS / REVIEW / FAIL

**不要**：
- 拉行情/财报原始数据 → `fin-stock` / `fin-earnings`
- 跑完整 DCF/相对/SOTP 估值 → `fin-valuation`（本 skill 只做单点验算）
- benford 样本 < 50 → 不可靠，CLI 会返回 `ok: null`
- 与 `fin-thesis-guardian` 的「论文漂移/红线」审查混淆：本 skill 只管数字对不对，不判断投资逻辑变没变

## 调用方式

```bash

# ① 市值验算（偏差 >5% 报警）
scripts/fin verify-data --mode market-cap --price 510 --shares 9.11e9 --reported 4.65e12 --currency HKD

# ② 估值指标（只填有的；缺的自动跳过）
scripts/fin verify-data --mode valuation --price 510 --eps 23.5 --bvps 120 --fcf-per-share 18 --dividend 2.4

# ③ 多源交叉（JSON {来源:数值}，--tolerance 默认 2%）
scripts/fin verify-data --mode cross-validate --field revenue --values '{"年报":7518,"Yahoo":7500,"StockAnalysis":7520}' --unit 亿

# ④ Benford（JSON 数组，≥50 个）
scripts/fin verify-data --mode benford --values '[1234,2345,3456,...]'

# ⑤ 三情景目标价（growth/pe 各三个：乐观 中性 悲观）
scripts/fin verify-data --mode three-scenario --price 510 --eps 23.5 --growth 0.15 0.08 0.0 --pe 25 20 15 --years 3

# ⑥ 报告数字审计 —— extract（承重数字 100% + 一般数字 15% 抽样；同一报告 seed 可复现）
scripts/fin verify-data --mode audit-report --audit-action extract --report watchlist/601689_拓普集团.md
# 可选：--ratio 0.15 --seed 12345
# extract 返回 items[{id,tier,selected,value,unit,label,...}]；逐条验算后为条目补上
# verified / deviation_pct / calculated+value 任一，再用 verdict 汇总：
scripts/fin verify-data --mode audit-report --audit-action verdict --results @audited_results.json --tolerance 2.0

# ⑦ 终值 PE 与三维翻转（roic/g/r 一律小数：0.20 = 20%，不要传 20）
scripts/fin verify-data --mode terminal-value --roic 0.20 --g 0.04 --r 0.10 --mcap 1000 --terminal-profit 120
# 可选：--years 10 --payout-ratio 0.02 --delta-roic 0.03 --delta-g 0.01 --delta-r 0.01 --target-irr 0.10
```

### audit-report 口径

- **承重数字 (`load_bearing`)**：标签/上下文命中 股本、总股本、市值、营收、收入、净利润、归母、EPS、PE、PB、PS、ROE、ROIC、FCF、自由现金流、目标价、止损、生死线、触发价、跌破、站上 等 → **100% 抽样检查**。偏差 >5% 或验算失败 → `FAIL`；1%–5% → `REVIEW`。
- **一般数字 (`general`)**：默认 15% 随机抽样（池子允许时最少 3 个、最多 30 个）；单条偏差超过 `--tolerance`（默认 2%）算失败，整体通过率 <70% → `FAIL`，70%–90% → `REVIEW`。
- **可复现**：不给 `--seed` 时用报告内容 SHA-256 前 8 位十六进制派生固定 seed；同报告重复运行抽样一致。
- **单位覆盖**：`万元`、`亿元`、`万亿`、`元/股`、`元`、`%`、`x`/`倍`、`B`/`M`/`T`、`$`、`HK$`。跳过代码块/日期/6 位股票代码噪音。
- **偏差公式**：`abs(calculated - value) / abs(value) * 100`，负数/零基准安全（基准为 0 且计算值非 0 记为验算失败）。
- `audit-report` 输出 `result.verdict` = `PASS` / `REVIEW` / `FAIL`，`result.items[]` 含逐条 `status` 与 `reason`；`ok` 仅在 PASS 时为 true。

### terminal-value 口径

- 公式：`PE_exit = (1 - g / ROIC) / (r - g)`，核心比值用 `Decimal` 精确计算；`reinvestment_rate = g/ROIC`，`implied_payout = 1 - g/ROIC`。
- **严格小数口径**：`--roic/--g/--r/--target-irr` 与 `--delta-*` 全部用小数（`0.20` = 20%）；任何比率绝对值 > 1 都显式拒绝并提示疑似百分数（绝不静默除以 100）。
- **非法边界不抛异常**：`r <= g`、`ROIC <= 0`、`g >= ROIC`、`r <= 0` → `result.ok=false` + `model_invalid_reason`，`exit_pe=null`（绝不返回荒谬负 PE）。
- 提供 `--mcap` 与 `--terminal-profit` 时输出隐含回报：`implied_returns.price_cagr`（纯价格复利）与 `total_irr`（若给 `--payout-ratio`，按「价格复利 + 股息率-稀释率」简化加总口径，**未计股息再投资复利**；不给则仅价格复利）。
- **三维 flip 敏感性**：对 ROIC / g / r 分别做 ±delta 扰动，返回每格 `exit_pe`、变化%、隐含 IRR、`flips_conclusion`；`target_irr` 默认取 `r`，汇总 `flip.flipping_dimensions` 与 `flip.conclusion`。
- 输出始终附带 `roic_judgment_warning`：稳态 ROIC 是核心主观判断值（尤其周期 / 制造业），公式不替代商业判断；`r-g < 5pct` 时给出分母过窄警告。

## 退出码

- `0` 命令成功（注意：`result.ok=false` 表示「算出来了但数据有问题」，命令本身仍是 0）
- `1` 计算失败（result 含 error）
- `2` argparse；`3` import 失败

## 你（Claude）的工作

1. **读 `result.flags`**：偏差/不一致/造假嫌疑都在这里，直接面向用户复述告警，别吞掉。
2. **区分两个 ok**：顶层 `ok` 是命令是否跑通；`result.ok` 是数据是否健康。cross-validate 离群、benford 异常时 `result.ok=false` 而顶层 `ok=true`。
3. **benford 不等于判罪**：不符合只是「值得深挖」，不是「确认造假」——按 `flags` 措辞，别越界下结论。
4. **cross-validate 取 consensus（中位数）**作为后续计算的参照值，并优先采信年报/交易所口径。
5. **audit-report verdict 不是自动判罪**：`FAIL`/`REVIEW` 条目逐条列给用户并回到原始报告/财报核对；`review_reasons` 与 `flags` 不要吞掉。