---
name: analyze-valuation
description: 三套估值口径 skill——DCF 两段（5 年显性 + 永续，含 bear/base/bull 三 scenarios）、相对估值（行业中位 PE × forward EPS / 行业中位 PB × BVPS）、SOTP 分部估值（需 segments 列表，单业务公司返 info）。当用户问「这家公司估值合理吗 / DCF 算出来值多少 / 同行业 PE 多少 / 现在贵不贵 / 折价多少 / 茅台合理价位」时调用。CLI 给 rubric + scenarios + 数据切片，**最终结论由 Claude 写**——三套口径互相对照才有意义，单一口径输出不要直接当结论。**不需要 LLM_API_KEY**。
---

# 估值三角 / Valuation

**架构说明**：本 skill 是**方法论 skill**——CLI 拉 FCF / PE / PB / shares 等输入，跑 DCF / 相对 数学，给 bear/base/bull scenarios + rubric。**Claude 必须三套口径对照读**，单一口径输出（尤其 DCF）对输入极度敏感，不能直接拍。

## 何时调用

**正向**：
- 「茅台现在估值合理吗」/「DCF 算出来值多少」
- 「AAPL 比同行业贵多少」/「forward PE 多少」
- 「SOTP 拆开茅台值多少」（一般会返回"单业务，不适用"）
- 「腾讯各业务分别值多少」（需要你手工给 segments）

**不要**：
- 「分析师怎么看 / 一致预期是多少」→ `analyze-estimates`（本 skill 用其 forward EPS）
- 「财报怎么样 / 业绩超预期吗」→ `analyze-earnings`
- 「能买能卖 / 买卖点位」→ `analyze-stock` (本 skill 不给买卖建议)

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 全部三套（默认）
$PY -m ai_cli valuation-data --code 600519

# 只跑 DCF
$PY -m ai_cli valuation-data --code AAPL --methods dcf

# 只跑相对估值
$PY -m ai_cli valuation-data --code NVDA --methods relative
```

## 退出码

- `0` 成功（即使部分 method 是 info，只要 bundle 出来都算 0）
- `1` handler 报错
- `2` 参数错误
- `3` 依赖缺失

## 输出

详细 schema 见 [references/valuation-schema.md](references/valuation-schema.md)。简要：

```json
{
  "ok": true,
  "command": "valuation-data",
  "result": {
    "code": "600519",
    "market": "cn",
    "current_price": 1685.0,
    "methods": {
      "dcf": {
        "rubric": "DCF 三段：...",
        "inputs": {"fcf_ttm": 5.2e10, "growth_5y_base": 0.08, "wacc_base": 0.09, ...},
        "scenarios": {
          "bear": {"per_share": 1280, "growth_5y_used": 0.03, "wacc_used": 0.11},
          "base": {"per_share": 1820, "growth_5y_used": 0.08, "wacc_used": 0.09},
          "bull": {"per_share": 2350, "growth_5y_used": 0.13, "wacc_used": 0.07}
        }
      },
      "relative": {
        "rubric": "相对估值：...",
        "current_pe": 28.5, "peer_median_pe": 24.0,
        "implied_price_pe": 1420, "pe_premium_pct": 18.7
      },
      "sotp": {
        "rubric": "SOTP 适用于多业务集团...",
        "info": "SOTP not applicable: no segments provided"
      }
    }
  }
}
```

## 你（Claude）的工作

### DCF 解读
1. **看 base 而非看绝对**：base 是默认假设的结果，bear / bull 是边界。如果 base × bear / bull 都比当前价低 → 整体偏贵；都高 → 整体偏便宜
2. **输入敏感度**：DCF 对 WACC / growth_5y 极度敏感。`scenarios.bear.per_share` vs `bull.per_share` 差距 > 50% 是常态，**不要单独引用 base**
3. **g_5y 的校准**：可以再调 `analyze-estimates` 拿 next_fy EPS 增速 ≈ 8-15%，比默认 8% 更合理时建议在评论中标注
4. **A 股 vs 美股 WACC 默认**：当前都是 9%。A 股小盘股 / 高风险板块手动调 11-13% 更合理
5. **DCF 不适用**：金融股（用 ROE × BV）、强周期股（EPS 不稳）、亏损成长股（FCF 为负）

### 相对估值解读
1. **`pe_premium_pct`**:
   - `> 30%`: 显著溢价，需要看是不是 ROE / 增速远高于同行
   - `-20% ~ 30%`: 区间内合理
   - `< -20%`: 显著折价，看是不是有结构性问题（治理 / 周期 / 业务模式）
2. **A 股行业 PE 中位的口径限制**：akshare `stock_industry_pe_ratio_cninfo` 是证监会行业分类的整体 PE，不是同业可比公司池中位。这是粗口径，作为方向参考用
3. **美股**：yfinance 的 forwardPE 已经是市场预期；用 forward 而不是 trailing

### SOTP 解读
1. **默认返 info**：本 skill 不自动拆。当用户问"腾讯按业务怎么估"，要么你自己手工给出 segments（每段 name / method / value）由 Claude 算 sum，要么直接告知 SOTP 需手工建模
2. SOTP **真正有用** 的场景：
   - 多业务集团（腾讯 / 阿里 / 美团 / 平安）
   - 持股结构复杂（含上市子公司）
   - 部分业务即将分拆 / IPO

### 三套互相对照
- DCF 中位 vs 相对估值 implied price **接近** → 共识强，估值可信度高
- 两者**差距 > 30%** → 至少一套假设有问题，要回头检查
- 都比当前价高很多 → 安全边际充足；都低 → 警惕

### 红线

- ❌ 单独引用 DCF base 当结论——DCF 是范围不是点
- ❌ A 股 ST 股 / 微盘股 / 主营巨变股，DCF 完全失效
- ❌ 港股数据稀疏，多半 `dcf.scenarios.base.per_share` 缺值，老实告诉用户
- ❌ peer_median_pe 是行业整体中位，**不是**严格可比公司组——粗口径，方向参考
- ❌ 不能用估值"算"出买卖点——估值给区间，买卖点是技术 + 流动性的事
