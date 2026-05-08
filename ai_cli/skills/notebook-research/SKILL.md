---
name: notebook-research
description: 把 A 股个股或主题（多股）的财报 PDF 同步到 Google NotebookLM 做深度研究。支持创建/增量同步/问答（带引用）/列出/删除。**需要** Google 账号 + `notebook-init` 一次性浏览器登录。**只支持 A 股**（cninfo 数据源）。
---

# notebook-research

把财报 / 公告 PDF 推到 NotebookLM，利用 NotebookLM 的 RAG + 引用 + 长上下文做"笔记本式"深度研究。CLI 默认只做投递；可选 `notebook-ask` 可让 agent 直接问答（会消耗 NotebookLM session，自用工具默认开启）。

## 何时调用

**正向**：
- "深度研究 600519"
- "把比亚迪近 5 年财报推到 notebook"
- "建一个白酒板块的 notebook 把茅台五粮液都放进去"
- "在那个白酒 notebook 里问问近 3 年毛利率横向对比"

**不要**：
- 港股 / 美股 → cninfo 不覆盖，本 skill 不支持
- 临时查"今天有什么公告" → 用 `analyze-disclosure`（只读 list，不下载 PDF）

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 首次：浏览器登录
$PY -m ai_cli notebook-init

# 单只票（默认每股一 notebook，近 3 年主财报）
$PY -m ai_cli notebook-sync --codes 600519
$PY -m ai_cli notebook-sync --codes 600519 --years 5 --all

# 主题 notebook（多股放一起）
$PY -m ai_cli notebook-sync --codes 002594,300750,002460 --notebook-name "新能源车 2026"

$PY -m ai_cli notebook-list
$PY -m ai_cli notebook-ask --code 600519 --q "..."
$PY -m ai_cli notebook-ask --notebook-name "新能源车 2026" --q "..."
$PY -m ai_cli notebook-delete --code 600519
```

## 退出码

- `0` 成功（含部分 source 失败但其他成功）
- `1` 全失败 / 认证失效 / notebook 创建失败
- `2` 参数错误（缺 `--notebook-name`、`--code` 与 `--notebook-name` 同时给等）
- `3` 依赖缺失（`notebooklm-py` 未装）

## 输出 (notebook-sync)

```json
{
  "ok": true,
  "command": "notebook-sync",
  "as_of": "...",
  "notebook_id": "uuid-...",
  "notebook_url": "https://notebooklm.google.com/notebook/uuid-...",
  "codes": ["600519"],
  "added": 4, "skipped": 8, "total": 12,
  "errors": [{"code": "600519", "title": "...", "error": "..."}]
}
```

## 你（Claude）的工作

1. **默认推主财报**：`--all` 是显式 opt-in；非主财报通常噪声大、占 NotebookLM source 配额
2. **主题 notebook 命名要稳**："白酒 2026"、"新能源车 2026"——名字一致才能复用，不要每次取不同名字
3. **问答要给上下文**：把 `notebook-ask` 返回的 `citations` 列出来，让用户能点回原始 PDF
4. **认证失效**：见 `auth_expired` 错误就提示用户跑 `notebook-init`，不要重试

### 红线

- ❌ 自己拼 PDF URL 直接下载——必须经 `notebook-sync` 走过 disclosure_fetcher 的过滤
- ❌ 看 `notebook-ask` 的答案不看 citations——可能是幻觉
- ❌ 把"主题 notebook"用到无关的板块（比如把 600519 塞进"半导体"）
