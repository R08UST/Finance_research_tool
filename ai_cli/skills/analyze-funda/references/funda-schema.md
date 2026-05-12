# funda-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,
  "command": "funda-data",
  "ticker": "NVDA",
  "result": {
    "ticker": "NVDA",
    "cik": "0001045810",          // 10-digit zero-padded
    "company_name": "NVIDIA CORP",
    "sic": "3674",
    "sic_description": "Semiconductors & Related Devices",
    "as_of": "2026-05-12T...",
    "filings": [ ... ],
    "summary": {"by_type": {...}, "returned": 10}
  },
  "errors": []
}
```

## filings[]

```jsonc
{
  "type": "10-Q",                            // SEC form code
  "filed_date": "2026-02-21",                 // 提交 SEC 日期
  "period_of_report": "2025-10-26",          // 财报期截止
  "accession_no": "0001045810-25-000123",    // SEC 唯一 ID
  "primary_doc": "nvda-20251026.htm",        // 主文档文件名
  "url": "https://www.sec.gov/Archives/edgar/data/1045810/000104581025000123/nvda-20251026.htm"
}
```

`primary_doc` 缺失时 `url` 回退到 EDGAR 浏览器入口（按 ticker + form 查询）。

## 错误情形

| 错误条件 | 返回 |
|---|---|
| ticker 不在 SEC ticker map | `{"error": "ticker XYZ not found in SEC EDGAR ticker map"}` |
| ticker 是 A 股 / 港股 | `{"error": "SEC EDGAR is US-only; use notebook-research..."}` |
| HTTP 失败 | `{"error": "http 429 from ..."}` (限速) 或网络错误 |
| `SEC_USER_AGENT` 缺失 + 限速 | 同上 + stderr WARNING |

## 配置

- `SEC_USER_AGENT="Your Name your.email@example.com"` —— SEC 政策要求，缺失时会用一个 fallback UA 并 WARN

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | handler 报错（ticker 找不到 / HTTP 挂 / 输入是非美股代码） |
| 2 | 参数错误 |
| 3 | 依赖缺失（requests 没装） |
