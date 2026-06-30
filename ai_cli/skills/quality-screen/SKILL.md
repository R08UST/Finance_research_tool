---
name: quality-screen
description: 去劣筛选 skill——7 条硬指标快速排除「非一流」公司，宁可漏网不可误杀。① 10 年平均 ROE < 8%（资本效率）② 5 年累计自由现金流为负（真金白银）③ 利息覆盖倍数 < 2x（偿债安全，银行/保险豁免）④ 长期毛利率 < 15%（定价权）⑤ 经营现金流/净利润 < 0.7（利润质量）⑥ 长期净利率 < 5%（抗风险）⑦ 5 年股本膨胀 > 20%（股东利益）。外加「战略投入期豁免」给上市<10年的高毛利新股松绑第①条。CLI 拉多年财报算出每条 pass/fail/unknown + A/B/C 数据置信分级，**结论由 Claude 写**。当用户问「这家公司是不是一流 / 帮我筛掉烂公司 / 这批标的哪些不及格 / 财务质量怎么样」时调用。A 股 6 位走 akshare，其余走 yfinance（需 data-all extra）。**不需要 LLM_API_KEY**。
---

# 去劣筛选 / Quality Screen

源自 xbtlin/ai-berkshire `quality-screen.md`，改写为本仓数据层契约：CLI 算指标，Claude 下判断。

**核心逻辑**：不是「选出好公司」，是「排除确定的非一流公司」——宁可漏网不可误杀。一条硬指标不过是**强排除信号**，不是自动否决；读 `value` 和 `flags` 再写结论。

## 何时调用

**正向**：
- 「腾讯/茅台/英伟达 是不是一流公司」/「财务质量过关吗」
- 「这批候选池帮我筛掉烂的」（逐个传 `--codes`）
- 「哪些公司利润是纸面富贵 / 现金流对不上利润」

**不要**：
- 「估值贵不贵」→ `analyze-valuation`
- 「行情/技术面」→ `analyze-stock`
- 行业/指数全成分筛选 → 先用别的方式拿到成分股代码，再把代码逗号拼进 `--codes`（本 skill 只吃代码列表，不自己拉成分股）

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 单个 / 批量（A 股走 akshare，美港股走 yfinance）
$PY -m ai_cli quality-screen-data --codes 600519
$PY -m ai_cli quality-screen-data --codes 600519,000858,AAPL,NVDA
```

## 退出码

- `0` 至少一个代码筛出来了；`1` 全失败；`3` import 失败（缺 akshare / yfinance extra）

## 你（Claude）的工作

1. **先看 `confidence`（A/B/C）**：A=数据充裕正常判 / B=部分推算，结论加权数据可靠性 / **C=数据稀缺，诚实标「灰色地带」，不要据此否决**（参见 AGENTS.md 信息置信分级）。
2. **逐条读 `metrics`**：`status` 为 `fail` 的是排除项，复述 `value` vs `threshold`；`unknown` 是数据缺失（**缺失≠通过也≠否决**）；`exempt` 是豁免命中。
3. **`passed_all_hard=true` 不等于「好公司」**——只代表没踩去劣线，是必要非充分条件。别把它写成买入理由。
4. **数据口径限制**（如实告知，别假装）：
   - A 股路径暂缺 `interest_coverage` 和 `share_dilution`（财报摘要无干净数据）→ 多为 `unknown`
   - yfinance 路径年报深度通常 ~4 年，ROE「10 年均值」实为可得年份均值，置信多为 B
5. **豁免只对第①条 ROE 生效**（战略投入期）；其余 6 条无豁免，硬过。
