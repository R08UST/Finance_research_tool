---
name: analyze-disclosure
description: 拉 A 股个股近期公告（财报、定增、重大合同、股东减持、回购、问询函等），用于回答「最近有什么公告 / 有没有发业绩预告 / 有没有重大事项 / 大股东减持公告 / 最近发布的财报」这类问题。源走 akshare 的巨潮披露接口，按时间排序返回 title / type / date / url。**只读**，不会下载 PDF。**不需要 LLM_API_KEY**。港股 / 美股暂未覆盖（建议改用 analyze-stock 的 --intel 走搜索）。
---

# 公告 / Disclosure

**架构说明**：纯数据读取——拉取近期公告标题、类型、日期、链接，**事件影响判断由你（Claude）写**。

## 何时调用

**正向**：
- 「600519 最近有什么公告」/「茅台最近发了什么」
- 「平安最近有没有发业绩预告」
- 「这只股票近 30 天有没有大股东减持」
- 「最近的财报披露日期」

**不要**：
- 港股 / 美股公告 → 用 `analyze-stock --intel`（走搜索）
- 公告**正文摘要** → 拿到 url 后用网页抓取（本 skill 不下载 PDF）
- 「股价为什么跌」→ `analyze-stock` 才有量价 + 资金 + 新闻

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 默认近 90 天，最多 30 条
$PY -m ai_cli disclosure-data --code 600519

# 拉近一年的所有重大公告
$PY -m ai_cli disclosure-data --code 600519 --days 365 --limit 100

# 港股 / 美股会返回 error；请改用 analyze-stock --intel
$PY -m ai_cli disclosure-data --code AAPL  # error: 仅支持 A 股
```

## 退出码

- `0` 成功（含「无符合条件的公告」）
- `1` 数据源全失败
- `2` 参数错误
- `3` 依赖缺失（特别是 akshare 版本太旧时）

## 输出

```json
{
  "ok": true,
  "command": "disclosure-data",
  "code": "600519",
  "source": "akshare:stock_notice_report",
  "window_days": 90,
  "items": [
    {"date": "2026-04-28", "title": "...", "type": "年度报告", "url": "http://..."},
    {"date": "2026-04-15", "title": "...", "type": "...", "url": "..."}
  ],
  "total": 12
}
```

公告 `type` 常见值：年度报告 / 半年报 / 一季报 / 三季报 / 业绩预告 / 业绩快报 / 关联交易 / 股东减持 / 股东增持 / 回购 / 重大合同 / 监管问询 / 重组 / 股权激励。

## 你（Claude）的工作

1. **按事件影响排序读**：业绩预告/财报 > 监管问询 > 股东减持/回购 > 重大合同 > 关联交易 > 例行披露
2. **找出关键 ≤ 5 条**——别把列表全列给用户，挑能影响股价的
3. **结合时间窗口**：某月密集出公告通常意味着到了披露周期或事件期
4. **缺位也是信号**：90 天没业绩预告但临近披露日，提示用户关注
5. **链接保留**——用户想看正文要能点过去

### 红线

- ❌ 自己编公告内容（你只看到 title/type/date/url）
- ❌ 看到`股东减持`就一律看空——要看比例和减持人身份
- ❌ 把公告日期当成事件发生日（很多是事后披露）
- ❌ 拿到 30 条全列出来——挑重点
