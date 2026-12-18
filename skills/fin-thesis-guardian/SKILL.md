---
name: fin-thesis-guardian
description: 投资论文守护者 skill（三种模式）：① 建立不可变论文基线 v1 + 稳定假设 ID 并写入 `watchlist/rules/<code_name>.yaml`；② 事件 / 季度红线检查（公告 PENDING_VERIFY、假设逾期/挑战、数据缺失 UNKNOWN）；③ 论文漂移检测（对比两版规则：事实变化 vs 估值变化 vs 措辞自我欺骗；删红线、推迟 next_review_date、放宽阈值必须标红并要人工确认；缺失原始基线时先建基线，绝不编造历史观点）。用于「记录我的投资逻辑 / 更新假设 / 检查逻辑是否变了 / 红线有没有破 / 论文有没有漂移」。组合检查按需引用 fin-portfolio，不主动拉全仓。不要用于简单问价（fin-guide）、纯数字验算（fin-verify）、单票异动归因（fin-news-pulse）或完整估值（fin-valuation）。
---

# fin-thesis-guardian · 投资论文基线与漂移守护

**架构**：规则权威源是 `watchlist/rules/<code>_<name>.yaml`；评估由纯函数规则引擎完成（`src/services/watch_rules.py`），不依赖 `LLM_API_KEY`。你负责建立/对比基线、审计证据、向用户要人工确认。

规则 YAML 关键字段（完整示例见仓库 `watchlist/rules/601689_拓普集团.yaml`）：
- `thesis_baseline`: `version`、`created_at`、`core_thesis`（≤200 字）、`red_lines`（不可随意删改）
- `hypotheses`: 稳定 ID `H1`/`H2`…，每条含 `statement`、`evidence_needed`、`check_cadence`、`next_review_date`、`falsification_condition`、`status`（active / challenged / falsified / archived）
- `triggers`: `price_triggers`（T1/T2/T3…）、`invalidation`（红线/失效触发）、`fundamental_triggers`（公告关键词）、`quality_checks`（关键数据槽）

## 三种模式（先判断用户要哪种）

### 模式 A · 建立论文基线 v1 + 假设 ID
1. 先查 `watchlist/rules/` 是否已有该 code 的规则文件：
   - **已有基线**：不得静默覆盖；如用户要修改，走模式 C 漂移审查并要求人工确认。
   - **没有基线**：新建 `watchlist/rules/<code>_<name>.yaml`（`version: 1`，`created_at` 用今天），把用户/现有证据中的核心论文压缩为 ≤200 字 `core_thesis`，列出 3–5 条可证伪的 `red_lines` 和 3–5 个稳定 `H1..Hn` 假设（必须写清 evidence_needed / falsification_condition / next_review_date）。
2. **绝不编造历史观点**：如果用户要求「补一份三个月前的基线」但没有原始记录，先明确说缺失原始基线，只能建立**今天起算**的基线 v1，不得虚构过去的判断或复核日。
3. 取数辅助（按需）：`scripts/fin bundle --profile screen --codes <code> --detail evidence` 或 `scripts/fin bundle --profile watch --codes <code> --detail full`；公告关键词只作待核查线索。
4. 写入后校验：`.venv/bin/python tools/run_watch_rule.py --rule <yaml> --json` 应能跑通（缺数据会是 UNKNOWN，不要用硬编码值填满）。

### 模式 B · 事件 / 季度红线检查
1. 取一次数据：`scripts/fin bundle --profile watch --codes <code> --detail full`。
2. 跑规则引擎：`.venv/bin/python tools/run_watch_rule.py --rule watchlist/rules/<code>_<name>.yaml --json`（或 shell 脚本 `tools/watch_601689.sh`）。
3. 读取并解释：
   - 触发器状态 `TRIGGERED` / `NOT_TRIGGERED` / `PENDING` / `PENDING_VERIFY` / `UNKNOWN`
   - **关键数据缺失 → `UNKNOWN`**：如实告知缺什么（`quality_checks` / `slot_meta`），绝不当作「无风险」或「无减持」。
   - **公告命中（尤其澄清/否认类措辞）→ 永远是 `PENDING_VERIFY`**：先核查公告正文，不自动确认订单/基本面。
   - **假设 `next_review_date < as_of` → `overdue`**：列出逾期天数与理由。
   - `needs_agent_review=false` 的静默日直接给确定性简报即可，不额外发挥。
4. 若用户要求核对持仓影响，**按需**引用 `fin-portfolio`（不要自动拉取组合/替用户交易）。

### 模式 C · 论文漂移检测（对比两版规则）
把旧版（git 历史/存档/用户提供的旧 YAML）与新版逐项 diff，并给每条变更分类：
1. **事实变化（fact change）**：新证据（财报/公告/数据）确实改变盈利或风险假设 → 允许更新，但必须引用证据来源与日期，保留旧假设 ID。
2. **估值变化（valuation change）**：只是价格/PE/市场情绪变了 → 更新价格触发器可以，但**不得**改写核心论文或删除红线；说明估值变化不改变事实假设。
3. **措辞自我欺骗（wording self-deception）**：实质论据没变，却弱化风险描述、把证伪条件写得更模糊、把「未兑现」说成「长期空间」→ 标红提醒。

**必须标红（RED）并要求人工确认的变更**：
- 删除任何 `red_lines` 或 `invalidation` 触发条件；
- 推迟 `next_review_date`（无新证据解释的延期）；
- 放宽阈值/价格区间/证伪条件（例如生死线下移、把「跌破 54.5」改成更低、把「必须放量」改成可选项）；
- 没有任何新事实证据却上调 `core_thesis` 确定性、或删除/改写失败假设的 `falsification_condition`。
未获人工确认前，**不得**把标红变更写入权威 YAML；把 diff、分类和需要确认的问题列给用户。
**纯措辞变化（同义改写、不改变事实/阈值/红线/日期）不构成基本面恶化或论文漂移**，标 `NO_MATERIAL_CHANGE` 即可。

## 调用方式

```bash
# 事件 / 季度检查（一次 bundle + 规则引擎；静默日无需 claude）
scripts/fin bundle --profile watch --codes <code> --detail full
.venv/bin/python tools/run_watch_rule.py --rule watchlist/rules/<code>_<name>.yaml --json

# 离线评估已保存 bundle
.venv/bin/python tools/run_watch_rule.py --rule <yaml> --bundle saved_bundle.json

# 全局索引：每个 code 的 thesis 版本 / 活跃与逾期假设数 / 最新报告日
.venv/bin/python tools/research_index.py
.venv/bin/python tools/research_index.py --brief
```

组合检查**按需**引用 `fin-portfolio`：只有用户明确问到「这些变化对我持仓意味着什么」时才调用；本 skill 不主动拉仓，不构成交易指令。

## 输出模板

```markdown
# 论文守护 · <name>(<code>) · 模式 A/B/C · 基线 vN
1. 当前基线：core_thesis + red_lines（摘要）
2. 假设表：ID | 状态(active/overdue/challenged) | 复核日 | 证据缺口 | 是否需更新
3. 触发器状态表（TRIGGERED/PENDING_VERIFY/UNKNOWN 必须显式出现）
4. 数据质量与置信度 A/B/C（slot_meta / quality_checks）
5. 漂移 diff（模式 C）：每条变更分类 + RED 标红项 + 需人工确认清单
6. 一句话结论 + 下一步复核日期
```

## 负面触发（不要用本 skill）

- 只问现价/涨跌 → `fin-guide` / `fin-stock`
- 纯数字验算/报告审计 → `fin-verify`
- 单日异动归因 → `fin-news-pulse`
- 完整 DCF/相对/SOTP 估值 → `fin-valuation`
- 财报前瞻/复盘 → `fin-earnings`
- 组合盈亏/风险告警本身 → `fin-portfolio`（本 skill 只在需要论文影响时按需调用它）
