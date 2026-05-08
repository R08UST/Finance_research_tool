# notebook-research skill — 设计文档

**日期**：2026-05-08
**状态**：设计已审定，进入实现规划

## 背景与目标

`Finance_research_tool` 现有 `analyze-disclosure` skill 走 akshare 拉 A 股公告**列表**（标题/类型/日期/URL），是只读 stdout JSON 数据层。

新 skill `notebook-research` 引入"深度研究"路径：把指定股票的财报与公告 PDF 同步到 Google NotebookLM，利用其内置 RAG、引用追踪、长上下文做笔记本式研究。后端走社区维护的 `notebooklm-py`（unofficial RPC，非每次浏览器自动化——playwright 仅初次登录用），用户需有 Google/Gemini 账号订阅。

参考项目：[CNinfo2Notebookllm](https://github.com/jarodise/CNinfo2Notebookllm)（仅借鉴主财报过滤逻辑与方法论；不抄 NotebookLM 上传链路或 persona 文本）。

### 设计哲学张力与解法

现有工具核心契约："无 LLM key、stdout JSON、agent 做推理"。新 skill **局部** 破坏这点（`notebook-ask` subcommand 会调用 NotebookLM RPC 拿 LLM 答案）。解法：

- **默认路径**（`notebook-init` / `notebook-sync` / `notebook-list` / `notebook-delete`）只做投递与状态维护，不做推理。
- **可选问答**（`notebook-ask`）显式标注"调用本命令意味着 CLI 消耗 NotebookLM session"。
- 哲学张力**仅本地化在 `notebook-ask` 一个 subcommand**，不渗透到其他 surface。

## 范围

### In scope
- A 股公告/财报 PDF 同步到 NotebookLM
- 一股一 notebook（默认）+ 主题 notebook（`--notebook-name` override）
- 增量同步（content-hash 去重）
- 主财报过滤（年报/半年报/一季报/三季报，排除摘要/英文版/更正）
- 可选问答 subcommand（带引用返回）
- 持久化本地 SQLite 状态（notebook ↔ code/theme 双向映射 + source 去重）
- 财报分析 persona 自写（方法论参考 CNinfo2Notebookllm，文本不抄）

### Out of scope (YAGNI)
- ❌ 跨 NotebookLM 账号管理 / 共享
- ❌ 自动定时同步（cron）
- ❌ NotebookLM 的 audio briefing / mind-map / slide-deck 自动生成（Web UI 一键即有，不进 CLI）
- ❌ 港股 / 美股（cninfo 不覆盖，与 `analyze-disclosure` 范围一致）
- ❌ cninfo 直连 fallback（初版只 akshare 主路径；留 hook，后续按需加）

## 架构

### 目录布局

```
ai_cli/
  cli.py                                       # 加 5 个 subcommand 分发
  skills/notebook-research/
    SKILL.md                                   # 触发词 + 调用方式 + 红线
    references/
      persona_prompt.md                        # 自写的财报分析师 persona
      manual_smoke_test.md                     # 手动验证步骤

src/
  agent/tools/notebook_tools.py                # handler 层（5 个动作）
  services/
    disclosure_fetcher.py                      # akshare 主 + cninfo fallback hook
    pdf_downloader.py                          # httpx + jittered rate-limit + hash 去重
    notebook_client.py                         # notebooklm-py 薄包装
  repositories/notebook_repository.py          # 2 张新表的 DAO
  storage.py                                   # 加新表的 ORM 定义

data/pdfs/{code}/                              # PDF 落盘位置（gitignored）

requirements.txt                               # 加 notebooklm-py + playwright
```

### 组件职责

#### `disclosure_fetcher` (`src/services/disclosure_fetcher.py`)
- `list_filings(code: str, years: int = 3, only_main: bool = True) -> list[Filing]`
- 调用现有 `disclosure_tools._try_akshare_notice` 拿原始列表
- 应用主财报过滤：基于标题正则识别"年报/半年报/季报"，去除"摘要/英文版/英文版/已取消/更正"
- `Filing` 数据类：`{date, title, type, url, code}`
- Fallback 钩子：函数签名预留 `_try_cninfo_direct(...)`，初版返回 None

#### `pdf_downloader` (`src/services/pdf_downloader.py`)
- `download(filing: Filing, dest_dir: Path) -> Path`
- httpx GET + 0.5–1.5s jittered sleep（CNinfo2Notebookllm 模式）
- 落盘命名：`{date}_{title_slug}_{url_hash8}.pdf`
- 重试：HTTP 失败重试 2 次，最终失败抛 `PdfDownloadError`
- 已存在同 hash 文件 → 直接返回路径不重下

#### `notebook_client` (`src/services/notebook_client.py`)
薄包装 `notebooklm-py`，把 RPC 调用收敛在一处：
- `ensure_authenticated() -> bool`：探活，失败抛 `NotebookAuthError`
- `create_notebook(label: str) -> str`：返回 notebook_id
- `add_pdf_source(notebook_id: str, pdf_path: Path) -> str`：返回 source_id
- `configure_persona(notebook_id: str, persona_text: str) -> None`
- `ask(notebook_id: str, question: str) -> {"answer": str, "citations": [...]}`
- `delete_notebook(notebook_id: str) -> None`

异常模型：
- `NotebookAuthError` → 上层转 stdout JSON 的 `auth_expired`
- `NotebookRpcError` → 单条 skip，记 errors[]
- 其他异常 → 透传

#### `notebook_repository` (`src/repositories/notebook_repository.py`)

```python
class NotebookResearch(Base):
    __tablename__ = "notebook_research"
    notebook_id      = Column(String, primary_key=True)
    label            = Column(String, nullable=False)
    label_kind       = Column(String, nullable=False)  # "code" | "theme"
    code             = Column(String, nullable=True, index=True)
    persona_set      = Column(Boolean, default=False)
    created_at       = Column(DateTime, server_default=func.now())
    last_synced_at   = Column(DateTime, nullable=True)

class NotebookSource(Base):
    __tablename__ = "notebook_sources"
    notebook_id      = Column(String, ForeignKey("notebook_research.notebook_id"),
                              primary_key=True)
    content_hash     = Column(String, primary_key=True)
    source_id        = Column(String, nullable=False)
    title            = Column(String)
    date             = Column(String)
    source_url       = Column(String)
    code             = Column(String)  # 主题 notebook 时追溯每份 PDF 来源股票
    added_at         = Column(DateTime, server_default=func.now())
```

DAO 接口：
- `get_or_create_for_code(code, label) -> (NotebookResearch, created: bool)`
- `get_or_create_for_theme(name) -> (NotebookResearch, created: bool)`
- `find_by_label(name) -> NotebookResearch | None`
- `record_source(notebook_id, content_hash, ...)`
- `is_source_synced(notebook_id, content_hash) -> bool`
- `list_all() -> list[NotebookResearch]`
- `delete(notebook_id)` 级联删 sources

#### `notebook_tools` handler (`src/agent/tools/notebook_tools.py`)

5 个 handler，对应 5 个 subcommand。所有 handler 返回 dict（被上层包成 stdout JSON）。

#### CLI 接线（`ai_cli/cli.py`）

加 5 个 subparser：`notebook-init`、`notebook-sync`、`notebook-list`、`notebook-ask`、`notebook-delete`。所有共享现有的 stdout JSON / stderr log / exit code 模型。

#### Skill (`ai_cli/skills/notebook-research/SKILL.md`)

触发词例子：
- "深度研究 600519"
- "建一个白酒板块的 notebook 把茅台五粮液都放进去"
- "把比亚迪近 5 年财报推到 notebook"
- "问 notebook：600519 近 3 年关联交易变化"

调用方式：5 个 subcommand 的范例 + 退出码 + 输出 schema。
红线：A 股 only、cookie 过期要重 init、`notebook-ask` 会消耗 token。

## 数据流

### `notebook-sync --code 600519 [--years N] [--all] [--notebook-name X]`

```
1. parse args
2. resolve company name (复用 src/data/ stock-name map)
3. notebook = repo.get_or_create_for_code(code) 或 get_or_create_for_theme(name)
   if created:
     notebook_id = client.create_notebook(label)
     client.configure_persona(notebook_id, load_persona())
     repo.persist(notebook_id, persona_set=True)
4. filings = disclosure_fetcher.list_filings(code, years, only_main=not all_)
5. for each filing:
     content_hash = sha256(filing.url)
     if repo.is_source_synced(notebook_id, content_hash): skip++; continue
     try:
       pdf_path = pdf_downloader.download(filing, data/pdfs/{code}/)
       source_id = client.add_pdf_source(notebook_id, pdf_path)
       repo.record_source(notebook_id, content_hash, source_id, ...)
       added++
     except (PdfDownloadError, NotebookRpcError) as e:
       errors.append({title, error: str(e)}); continue
     except NotebookAuthError:
       # 不再继续，立刻返回 auth_expired
       return {ok: false, error: "auth_expired", ...}
6. repo.update_last_synced(notebook_id)
7. return {
     ok: true,
     notebook_id,
     notebook_url: f"https://notebooklm.google.com/notebook/{notebook_id}",
     added, skipped, total: added + skipped,
     errors,
   }
```

### `notebook-ask --code X --q "..."` 或 `--notebook-name X --q "..."`

```
1. resolve notebook_id from code 或 name
2. result = client.ask(notebook_id, q)
3. return {ok: true, notebook_id, answer: result.answer, citations: result.citations}
```

### `notebook-init`

```
1. 调 notebooklm-py 的 login 流程（playwright 打开 Chromium）
2. 用户在浏览器登录 Google
3. cookie 存到 notebooklm-py 默认凭据路径
4. 探活：list notebooks → 成功即 OK
5. return {ok: true, message: "logged in"}
```

## 错误处理

| 场景 | 行为 | exit code |
|---|---|---|
| 首次未 login → 调 sync/ask | `{error: "auth_required", remediation: "run: python -m ai_cli notebook-init"}` | 1 |
| Cookie 过期 | `{error: "auth_expired", remediation: ...}` | 1 |
| akshare 全部失败 | 复用 `disclosure_tools` 现有错误，透传 | 1 |
| 单条 PDF 下载失败 | skip + `errors[]` 记录，继续 | 0（除非全失败）|
| 单条 NotebookLM upload 失败 | 同上 | 0 |
| 本地磁盘满/权限 | fail-fast，不部分上传 | 1 |
| `notebook-delete` 找不到 | `{error: "not_found"}` | 1 |
| `--code` + `--notebook-name` 同时给 | `--notebook-name` 优先（PDF 进主题 notebook） | 0 |

## 测试策略

### Unit (pytest, 现有 `ai_cli/tests/` 风格)

- `test_disclosure_fetcher.py`：mock akshare → 验证主财报过滤、years 截断、error 透传
- `test_pdf_downloader.py`：mock httpx → 验证去重、rate limit、重试、命名
- `test_notebook_client.py`：mock notebooklm-py → 验证异常分类（auth/rpc/other）
- `test_notebook_repository.py`：sqlite 内存库 → 验证 CRUD + 级联删
- `test_notebook_tools.py`：mock 所有 service → 验证每个 handler 的 stdout JSON shape + 错误码
- `test_cli_dispatch.py`：argparse 路由 → 验证 5 个 subcommand 正确分发

### 手动 (`tests/manual/notebook_smoke.md`)

集成测试不自动化（需真 Google 登录）。文档列：
1. `notebook-init` 浏览器登录
2. `notebook-sync --code 600519 --years 1`，看 NotebookLM Web UI 验证 sources 出现
3. `notebook-ask --code 600519 --q "ROE 趋势"`，看是否带 citations
4. 第二次 sync 同 code，验证 skipped 计数 > 0
5. `notebook-delete --code 600519`，验证云端 + 本地都清干净

## 依赖增量

`requirements.txt`：
```
notebooklm-py>=0.3.4
playwright>=1.40
```

不拆 `requirements-notebook.txt`——自用工具不在乎主依赖洁净度。

## Persona prompt（`references/persona_prompt.md`）

自写、不抄 CNinfo2Notebookllm。结构：

- **核心立场**：财报首要功能是**排雷**（不是选股）。看不到的东西比看到的东西重要。
- **顺序**：宏观/行业 → 资产负债表（货币资金 / 应收账款 / 存货 / 商誉雷点）→ 利润表（毛利率趋势 / 三费率）→ 现金流量表（经营 / 投资 / 筹资三流匹配）→ 关联方 → 估值
- **输出格式**：每节 ≤ 200 字 = 关键数字 + 判断 + 红线触发条件
- **强制引用**：每个判断必须引用 source（NotebookLM 默认行为，prompt 里明示）

## 实现顺序建议（给 writing-plans 的提示）

按从底向上、可独立验证的顺序：

1. **持久化层**：`notebook_repository.py` + `storage.py` 表定义 + 单测
2. **NotebookLM 客户端**：`notebook_client.py` + 异常分类 + mock 单测
3. **PDF 下载器**：`pdf_downloader.py` + mock 单测
4. **公告 fetcher**：`disclosure_fetcher.py`（封装 + 主财报过滤）+ 单测
5. **handler 层**：`notebook_tools.py` 5 个 handler + 串联单测
6. **CLI 接线**：`cli.py` 加 subparser + 端到端 mock 测
7. **Skill 文档 + persona**：`SKILL.md` + `persona_prompt.md` + `manual_smoke_test.md`
8. **README 更新** + `requirements.txt` 增量
9. **手动 smoke**（用户真账号执行）

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| Google 改 NotebookLM 内部 RPC | 锁版本到当前 stable；升级时手动跑 smoke 测；cookie/RPC 失败有清晰错误信息引导 user |
| Google 账号被风控 | 加 jittered rate limit；PDF 上传也加间隔；用户已知"自用、订阅都有"接受此风险 |
| akshare URL 字段格式变 | 现有 `disclosure_tools.py` 的 candidates 容错继续生效；fallback 钩子留好 |
| 增量同步幂等性 | content-hash 主键去重 + 单测覆盖 |
| Windows 兼容（playwright + 中文） | notebooklm-py 0.3.4 已自动处理 `WindowsSelectorEventLoopPolicy` + `PYTHONUTF8=1`，无需额外工作 |

## 决策记录

| 决策点 | 选择 | 理由 |
|---|---|---|
| 分析后端 | NotebookLM via notebooklm-py | 用户场景 = 笔记本式深度研究；订阅成本沉没；引用追踪+音频简报独有 |
| CLI 形态 | 投递 + 可选问答（C） | 哲学张力局部化在 `notebook-ask` 一处 |
| Notebook 组织 | 一股一本默认 + 主题 override（C） | 跨公司对比是 NotebookLM 高价值用法 |
| PDF 来源 | akshare 主路径 + cninfo fallback hook（C） | 复用最多；fallback 钩子让后续易加 |
| 新 skill vs 扩展现有 | 新 skill | 现有 `analyze-disclosure` 单一职责（只读 list），不污染 |
| Spec review subagent | 跳过 | 自用工具 ~600 行；用户预先批准跳过 |
