---
name: analyze-saas-valuation
description: 美股 SaaS 估值压缩 skill。算 EV/ARR（ARR 用 revenue_ttm 代理）+ Rule of 40 + peer 同业百分位。当用户问「CRM 估值压缩到什么程度 / SaaS 板块当前 EV/ARR 倍数 / NET 在同业里贵不贵 / Snowflake Rule of 40 多少」时调用。CLI 走 yfinance 拉 target + peer 财务数据；peer 默认 24 只内置 SaaS 名单（含 CRM / NOW / SNOW / DDOG / NET / CRWD / ZS / PANW / MDB 等），可用 `--peers` 自定义。**仅美股**（A 股 SaaS 数据稀疏，方法不适用）。**不需要 LLM_API_KEY**。
---

# SaaS 估值压缩 / SaaS Valuation Compression

**架构说明**：本 skill 是**方法论 skill**——CLI 拉 target + peer 的 yfinance 数据，计算 EV/ARR + Rule of 40 + peer 百分位，给 rubric，**Claude 解读"贵不贵 / 压不压得动"**。

## 何时调用

**正向**：
- 「CRM 估值压缩多少了」/「SaaS 板块当前 EV/ARR 倍数」
- 「Snowflake 在同业里贵不贵」
- 「Rule of 40 这只过线吗」
- 「DDOG 当前估值百分位多少」

**不要**：
- 非 SaaS 美股 → 走 `analyze-valuation` 的相对估值（按行业 PE/PB）
- A 股 / 港股 SaaS → **不支持**，数据稀疏不适用此方法
- 单只股票的 DCF / SOTP → `analyze-valuation`
- 「下一财季营收预测」→ `analyze-estimates`

## 调用模式 ⚠️ 高体积输出 + 慢

**本 skill 单次输出 20-40 KB**（24 个 peer × yfinance info 完整字段）**且慢（30-60s 顺序拉 peer）**。**默认建议走 subagent**：

| 场景 | 模式 |
|---|---|
| 单 ticker 用默认 peer 池（24 只） | **subagent 调用**（推荐默认） |
| 自定义 peer 池 ≤ 5 只 + 用户在追问 | **主 context 直接调** |
| 批量多 target 估值压缩对比 | **subagent 调用** |
| 主 context 已经叠了 2+ skill | **subagent 调用** |

**subagent 调用模板**：

```
description: "SaaS valuation compression for <TICKER>"
prompt: "
跑 `python -m ai_cli saas-valuation-data --ticker <TICKER>`（≥ 30s，慢）。
读完 stdout JSON 用 ≤800 字（中文）报告：

1. Target 指标：ev_arr / revenue_ttm / revenue_growth_pct / fcf_margin_pct / operating_margin_pct / rule_of_40 全列出
2. Peer compression：
   - peer_count（实际成功拉到的）
   - peer_median / p25 / p75 EV/ARR
   - target_percentile（百分位）+ target_vs_median_pct
3. 四象限判断（按 EV/ARR × Rule of 40）：
   - 贵但合理（EV/ARR 高 + Rule40 > 40）
   - 价值机会（EV/ARR 低 + Rule40 > 40）
   - 价值陷阱（EV/ARR 低 + Rule40 < 30）
   - 危险（EV/ARR 高 + Rule40 < 30）
4. peer_universe_used 实际拉到几只（不展开列表）；如果 peer_count < 10 标注'样本偏少，慎用百分位'
5. 给一句最终判断 + 关键警示（参考 notes 字段的 caveats）
不要回原始 JSON。
"
```

主 Claude 拿总结后写最终判断。需要看个别 peer 详情时可再 dispatch 一次单 peer 调用。

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 内置 SaaS peer 池
$PY -m ai_cli saas-valuation-data --ticker CRM

# 自定义 peer 池
$PY -m ai_cli saas-valuation-data --ticker SNOW --peers DDOG,NET,MDB,CRWD
```

## 退出码

- `0` 成功
- `1` handler 报错（ticker 找不到 / 非 SaaS / 全 peer 失败）
- `2` 参数错误
- `3` 依赖缺失（yfinance）

## 输出

详细 schema 见 [references/saas-valuation-schema.md](references/saas-valuation-schema.md)。简要：

```json
{
  "ok": true,
  "result": {
    "ticker": "CRM",
    "metrics": {
      "ev_arr": 7.2,
      "revenue_ttm": 38.5e9,
      "revenue_growth_pct": 8.5,
      "fcf_margin_pct": 28.4,
      "operating_margin_pct": 21.2,
      "rule_of_40": 36.9
    },
    "peer_compression": {
      "peer_count": 18,
      "peer_median_ev_arr_current": 9.8,
      "peer_p25_ev_arr_current": 6.4,
      "peer_p75_ev_arr_current": 14.2,
      "target_percentile": 35.0,
      "target_vs_median_pct": -26.5
    },
    "peer_universe_used": ["NOW", "WDAY", "ADBE", ...],
    "rubric": "SaaS 估值三角...",
    "notes": ["ARR is approximated by revenue_ttm", ...]
  }
}
```

## 你（Claude）的工作

### EV/ARR 解读

| target_vs_median_pct | 解读 |
|---|---|
| `> +30%` | 显著溢价 — 看是不是增长 / 利润率高于中位 |
| `+10% ~ +30%` | 中位上方，可能反映质量溢价 |
| `-10% ~ +10%` | 大盘 — 价格反映共识 |
| `-30% ~ -10%` | 折价 — 可能是增长降速 / 盈利问题 / 治理担忧 |
| `< -30%` | 显著折价 — 看是不是"价值陷阱"还是"市场误判" |

### Rule of 40 解读

| `rule_of_40` | 含义 |
|---|---|
| `> 40` | 健康 —— 增长 + 盈利双优 |
| `30 ~ 40` | 合格 —— SaaS 的及格线 |
| `20 ~ 30` | 警示 —— 增长不足以补 burn |
| `< 20` | 不达标 —— 大概率 EV/ARR 也会下杀 |

> 注：CLI 用 `revenue_growth_pct + fcf_margin_pct`。如果 FCF margin 为 null，**Claude 退而用 operating_margin_pct** 重算（数据已在 metrics 里）。

### Peer Compression 视角

- 当前 peer median EV/ARR 是横截面快照
- 历史 compression（2 年前 vs 当前）**本 skill 不自动算**——CLI 不存历史 peer data
- 想要时间序列：让用户多次保存输出，或用 `analyze-stock --days 720` 看 target 自身估值带（但那是 PE 不是 EV/ARR）

### 三角对照
1. EV/ARR 高 + Rule of 40 > 40 → 贵但合理
2. EV/ARR 高 + Rule of 40 < 30 → 危险，估值难撑（典型 2021 后调整路径）
3. EV/ARR 低 + Rule of 40 > 40 → 价值机会（市场暂时低估）
4. EV/ARR 低 + Rule of 40 < 30 → 价值陷阱

### 红线

- ❌ ARR ≠ revenue_ttm —— 真正的 ARR 只有公司财报电话会才说；本 skill 是 pragmatic proxy
- ❌ 非 SaaS 股票套这个 skill —— peer 池是 SaaS，硬比无意义
- ❌ Rule of 40 只是一个 heuristic —— 早期增长股可以 70%+30% 也能合规，成熟期 5%+45% 也行
- ❌ peer 池**不是**严格行业匹配——基础设施 SaaS (DDOG/NET) vs 应用 SaaS (CRM/NOW) 估值逻辑不同
- ❌ 不能用本 skill 算 NRR / Magic Number —— yfinance 没这两个字段
- ❌ peer 拉慢 —— 24 个 ticker 顺序拉 yfinance，慢则 1 分钟，多次调用前给用户预期
