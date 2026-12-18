---
name: fin-quick-screen
description: 10 分钟巴菲特 6 道闸门快筛 skill（PASS / FAIL / GRAY + A/B/C 数据置信度）。当用户说「快速筛一下这只票 / 10 分钟看懂 / 值不值得继续研究 / 排除烂公司 / 初筛」或给出一串代码要做去劣快筛时调用；固定用一次 `scripts/fin bundle --profile screen --codes <csv> --detail evidence`。闸门 1「能力圈」必须反问投资者，Agent 不得替投资者回答；数据稀缺的 C 级公司（尤其产业链 Layer 2/3 隐形冠军）一律标 GRAY，绝不误杀。不要用于只问现价/走势（用 fin-guide 或 fin-stock）、深度估值/DCF（用 fin-valuation）、每日盯盘（用 fin-stock/fin-thesis-guardian）、财报前瞻（用 fin-earnings）或持仓盈亏（用 fin-portfolio）。
---

# fin-quick-screen · 巴菲特 6 道闸门 10 分钟快筛

**架构**：本 skill 只做**初筛分诊**，不写深度报告。CLI 返回原始数据，判断由你（Claude）完成，不需要 `LLM_API_KEY`。

## 何时调用（正反互斥）

**正向**：
- 「快速筛一下 600519 / 帮我把这几只票初筛掉 / 10 分钟看懂这家公司值不值得继续研究」
- 用户给出一组代码 (`<csv>`) 要做**去劣**第一关，先排除明显不合格，再决定是否进入深研

**不要（改用别的 skill）**：
- 只问现价 / 涨跌 / 走势 → `fin-guide` → `bundle --profile snapshot`
- 深度估值 / DCF / SOTP / 目标价 → `fin-valuation`
- 持仓盈亏 / 集中度 / 止损 → `fin-portfolio`
- 财报前瞻 / 复盘 → `fin-earnings`
- 公告核实 / 减持 / 问询函 → `fin-disclosure`
- 每日规则盯盘 / 假设复核 → `fin-thesis-guardian` / `fin-stock`

## 调用方式（一次取数）

```bash
scripts/fin bundle --profile screen --codes <csv> --detail evidence
```

`screen` profile 槽位：`quote` + `quality_screen` + `valuation` + `disclosure`（30d）。
先看 `slot_meta` / `sufficiency`：`failed` / `missing` 的槽位如实标数据缺口，**不得把缺数据当作「无风险」**。

## 六道闸门（每道必须输出 PASS / FAIL / GRAY）

| # | 闸门 | 只看什么 | PASS | FAIL | GRAY |
|---|---|---|---|---|---|
| 1 | **能力圈** | 用户能否用 3 句话说明「它靠什么赚钱、10 年后为什么还在」 | 用户已明确说清 | 用户明确说不懂/超出能力圈 | **必须反问投资者**；Agent 不得代答。未回答前一律 `GRAY（待投资者确认）` |
| 2 | 护城河 / 定价权 | 毛利率稳定性、ROE/ROIC、客户转换成本、网络效应、成本优势（`quality_screen` + 定性证据） | 高 ROE/ROIC 且毛利稳定、有清晰壁垒 | 同质化、无定价权且指标走弱 | 指标缺失、行业特殊或数据年限不足 |
| 3 | 盈利质量与现金流 | 净利率、经营现金流 / 净利润、FCF、应收/存货异常（`quality_screen`） | 现金流匹配利润、FCF 为正、无爆雷 flags | 利润与现金流长期背离、频繁融资 | 关键字段缺失或口径不明 |
| 4 | 财务安全 | 负债率、利息覆盖、现金储备、短期偿债（`quality_screen`） | 低杠杆、覆盖充足 | 高杠杆且利息覆盖不足、流动性危机 | 数据不足或金融/周期行业口径不适用 |
| 5 | 管理层与资本配置 | 股本膨胀/回购/分红、大股东减持、定增/H 股融资（`quality_screen` + `disclosure`） | 长期不稀释、回购/分红合理、无减持 | 持续摊薄、高位减持、乱并购 | 公告拉取失败或缺历史记录（别假定「无减持」） |
| 6 | 估值与安全边际 | `valuation` 三法（DCF/相对/SOTP）+ 现价；缺一项用可比值并注明 | 现价明显低于保守内在价值 | 明显高估且无安全边际 | 估值方法全部失败 / 亏损无 PE / 缺关键输入 |

## 铁律（必须遵守）

1. **闸门 1 反问投资者**：你的输出里必须有一句直接问投资者的问题（例如「你是否能说清它未来 10 年靠什么赚钱？」）；在用户回答前闸门 1 = `GRAY`，**绝不替用户判断能力圈**。
2. **C 级数据缺口 → `GRAY`，不是 `FAIL`**：`quality_screen.confidence == "C"` 或 `data_years` 不足、字段缺失时，明确标 `GRAY（数据不足）` + `confidence=C`。**「资料少」不等于「看不懂/不达标」**——产业链 Layer 2/3 隐形冠军常常数据稀缺，宁可标灰交给用户/一手资料，也不要用「填不满表格」误杀。
3. **必须给 A/B/C 置信度**：优先用 `quality_screen.confidence`（A 数据充裕 / B 需推算 / C 信息稀缺）；若该槽位缺失，按数据完整度手动标级并说明。
4. **总评规则**：任一闸门 `FAIL`（且置信度 A/B）→ 总评 `FAIL`；无 FAIL 但有任一 `GRAY` → 总评 `GRAY`；六个全 `PASS` → 总评 `PASS`。总评只是分诊，不是买卖建议。
5. **停止条件**：输出六闸门表 + 置信度 + 下一步建议即停。用户若要深入，再按需接 `fin-valuation`（贵不贵）或 `fin-thesis-guardian`（建论文基线与假设 ID）。

## 输出模板（简洁中文）

```markdown
# 快筛 YYYY-MM-DD · <name>(<code>) · 总评 PASS/FAIL/GRAY · 置信度 A/B/C
1. 能力圈反问：<向投资者提出的问题> → GRAY（待确认）
2. 六闸门表：闸门 | 结论(PASS/FAIL/GRAY) | 关键证据(带数字) | 缺口说明
3. 数据置信度：A/B/C + 理由（slot_meta 中 failed/missing 的槽位）
4. 一句话结论：继续研究 / 暂缓（标灰）/ 排除，以及下一步用哪个 fin-* skill
```

## 数据纪律

- 任何市值/PE/PB/目标价等承重数字写进结论前，如有疑虑用 `fin-verify` 验算；不要心算。
- `slot_meta.status != ok` 的槽位、`{"error": ...}` 必须在报告中出现，不能静默跳过。
- 技术参考，非投资建议。
