---
name: analyze-funda
description: 拉美股个股最近的 SEC EDGAR filings 列表（10-K 年报 / 10-Q 季报 / 8-K 重大事件 / DEF 14A 委托书等）。当用户问「NVDA 最近的 10-Q 在哪 / AAPL 上次 8-K 讲了什么 / 给我看看特斯拉的最新季报 / 这家公司最近向 SEC 报了什么」时调用。CLI 走免费的 SEC EDGAR API：ticker → CIK → submissions → 过滤出指定 form types。返回 url 让 Claude 接着读，**不下载 PDF / 不翻译 / 不摘要**。**仅美股**，A 股 / 港股请用 `notebook-research`。需要设置 `SEC_USER_AGENT` 环境变量（SEC 要求标识请求方）；缺失时仍可跑但可能被限速。**不需要 LLM_API_KEY**。
---

# 美股 SEC Filings / SEC EDGAR

**架构说明**：本 skill 是**数据层 skill**——只拉 filings 列表（type / 日期 / 报告期 / url），**不下载、不翻译、不摘要**。Claude 拿 url 后可走 WebFetch / NotebookLM 等下游处理。

## 何时调用

**正向**：
- 「NVDA 最近的 10-Q 链接」/「AAPL 上次 10-K 在哪」
- 「这家公司最近的 8-K 都报了啥」（→ 拉 8-K list）
- 「最新的 DEF 14A」/「proxy filing」
- 「最近几份 13F 持仓披露」（13F 类型）

**不要**：
- A 股财报 → `notebook-research`（cninfo / NotebookLM）
- 港股财报 → SEC 不覆盖；目前没有自动化通道，提示用户去港交所披露易
- 财务**指标**（PE / ROE / 营收）→ `analyze-stock` / `analyze-valuation`
- 业绩**点评** → `analyze-earnings`

## 配置

**强烈建议**设置环境变量（SEC 政策要求）：

```bash
export SEC_USER_AGENT="Your Name your.email@example.com"
```

未设置时仍能跑，但 SEC 可能限速 / 拒绝；返回 `{"error": "http 429"}` 时知道是这个原因。

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 默认 10-K / 10-Q / 8-K，最多 10 条
$PY -m ai_cli funda-data --ticker NVDA

# 只看年报和季报
$PY -m ai_cli funda-data --ticker AAPL --types 10-K,10-Q --limit 8

# 只看 8-K（重大事件）
$PY -m ai_cli funda-data --ticker TSLA --types 8-K --limit 20
```

## 退出码

- `0` 成功（即使 ticker 不在 SEC 也算正常，给 error 提示）
- `1` handler 报错（ticker 找不到 / 网络挂）
- `2` 参数错误
- `3` 依赖缺失（requests 没装）

## 输出

详细 schema 见 [references/funda-schema.md](references/funda-schema.md)。简要：

```json
{
  "ok": true,
  "command": "funda-data",
  "ticker": "NVDA",
  "result": {
    "ticker": "NVDA",
    "cik": "0001045810",
    "company_name": "NVIDIA CORP",
    "sic": "3674",
    "sic_description": "Semiconductors & Related Devices",
    "filings": [
      {
        "type": "10-Q",
        "filed_date": "2026-02-21",
        "period_of_report": "2025-10-26",
        "accession_no": "0001045810-25-000123",
        "primary_doc": "nvda-20251026.htm",
        "url": "https://www.sec.gov/Archives/edgar/data/1045810/000104581025000123/nvda-20251026.htm"
      },
      ...
    ],
    "summary": {"by_type": {"10-K": 1, "10-Q": 3, "8-K": 6}, "returned": 10}
  }
}
```

## 常见 filing 类型速查

| Type | 含义 |
|---|---|
| `10-K` | 年度报告（最全，含审计财报） |
| `10-Q` | 季度报告（未审计） |
| `8-K` | 重大事件即时披露（CEO 变更 / 并购 / 重大合同 / 业绩预告等） |
| `DEF 14A` | 委托书（年会议程 / 高管薪酬 / 股东提案） |
| `S-1 / S-3` | 增发 / IPO 注册声明 |
| `13F-HR` | 机构 ≥ $100M 持仓季报（每季度滞后 45 天披露） |
| `SC 13G / 13D` | ≥ 5% 大宗持股披露（13G 被动，13D 主动） |
| `4` | 内部人买卖（董监高 + ≥ 10% 股东） |
| `424B*` | 招股说明书最终版 |

## 你（Claude）的工作

1. **拿到 url 接着读**：
   - 短 8-K → 走 WebFetch 直接读
   - 长 10-K / 10-Q → 提示用户先把 url 推到 NotebookLM（虽然 `notebook-research` 主路径是 A 股，NotebookLM 本身能接美股 PDF）
2. **解读时间**：
   - `filed_date` 是**报给 SEC 的日期**
   - `period_of_report` 是**报告期截止日**（10-Q/10-K 的财季末）
   - 两者间隔通常 30-90 天
3. **8-K 是重点**：是 ad-hoc 披露，重大事件第一时间。看到 `item 2.02` (业绩) / `item 5.02` (高管变更) / `item 1.01` (重大协议) 是高信号项
4. **13F 看持仓变化**：要主动跨季比对，本 skill 不做差分，需要 Claude 拉两份 13F 自己对
5. **内部人 form 4**：连续大额减持是警示信号，但短期管理层行权属于常态

### 红线

- ❌ 拿到 url 就**编**内容——必须用 WebFetch 或类似工具实拉
- ❌ 港股 / A 股套这个 skill —— 不会有数据，会返回 `error: SEC EDGAR is US-only`
- ❌ filing 数 = 信号强度 —— 不一定，8-K 可能是季度合规披露不是大事
- ❌ filed_date 跟报告期混着说 —— 解读时分清"披露日"和"报告期"
- ❌ 不设 SEC_USER_AGENT 还连续拉 —— 容易触发限速
