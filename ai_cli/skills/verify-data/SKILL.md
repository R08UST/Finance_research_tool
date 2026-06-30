---
name: verify-data
description: 精确十进制验算 + 财务造假烟雾测试 skill——零依赖（仅 stdlib decimal/math）。五种模式：① market-cap 验算市值=股价×总股本 vs 报告市值；② valuation 从每股原始数据反推 PE/PB/ROE/P-FCF/股息率/PS；③ cross-validate 多源交叉验证（中位数为参照，超容差报警）；④ benford Benford 定律首位数字分布检测（≥50 样本）；⑤ three-scenario 三情景目标价（精确复利）。当你（Claude）在投研中要写下任何市值/估值/目标价数字、或对一组财务数据起疑时调用——LLM 心算会漂（浮点误差/单位混淆/股本过期），让 CLI 用 Decimal 把数算死再下结论。**不需要 LLM_API_KEY**。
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

**不要**：
- 拉行情/财报原始数据 → `analyze-stock` / `analyze-earnings`
- 跑完整 DCF/相对/SOTP 估值 → `analyze-valuation`（本 skill 只做单点验算）
- benford 样本 < 50 → 不可靠，CLI 会返回 `ok: null`

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# ① 市值验算（偏差 >5% 报警）
$PY -m ai_cli verify-data --mode market-cap --price 510 --shares 9.11e9 --reported 4.65e12 --currency HKD

# ② 估值指标（只填有的；缺的自动跳过）
$PY -m ai_cli verify-data --mode valuation --price 510 --eps 23.5 --bvps 120 --fcf-per-share 18 --dividend 2.4

# ③ 多源交叉（JSON {来源:数值}，--tolerance 默认 2%）
$PY -m ai_cli verify-data --mode cross-validate --field revenue --values '{"年报":7518,"Yahoo":7500,"StockAnalysis":7520}' --unit 亿

# ④ Benford（JSON 数组，≥50 个）
$PY -m ai_cli verify-data --mode benford --values '[1234,2345,3456,...]'

# ⑤ 三情景目标价（growth/pe 各三个：乐观 中性 悲观）
$PY -m ai_cli verify-data --mode three-scenario --price 510 --eps 23.5 --growth 0.15 0.08 0.0 --pe 25 20 15 --years 3
```

## 退出码

- `0` 命令成功（注意：`result.ok=false` 表示「算出来了但数据有问题」，命令本身仍是 0）
- `1` 计算失败（result 含 error）
- `2` argparse；`3` import 失败

## 你（Claude）的工作

1. **读 `result.flags`**：偏差/不一致/造假嫌疑都在这里，直接面向用户复述告警，别吞掉。
2. **区分两个 ok**：顶层 `ok` 是命令是否跑通；`result.ok` 是数据是否健康。cross-validate 离群、benford 异常时 `result.ok=false` 而顶层 `ok=true`。
3. **benford 不等于判罪**：不符合只是「值得深挖」，不是「确认造假」——按 `flags` 措辞，别越界下结论。
4. **cross-validate 取 consensus（中位数）**作为后续计算的参照值，并优先采信年报/交易所口径。
