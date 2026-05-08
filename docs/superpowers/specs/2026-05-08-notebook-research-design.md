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
- `download(filing: Filing, dest_dir: Path) -> DownloadedPdf`
- 返回 `DownloadedPdf(path: Path, content_hash: str, bytes_size: int)`
- httpx GET + 0.5–1.5s jittered sleep（CNinfo2Notebookllm 模式）
- 重试：HTTP 失败重试 2 次，最终失败抛 `PdfDownloadError`

**强制每次拉远端**——不基于本地文件路径短路：
1. 总是发起 HTTP GET 取 PDF bytes
2. `content_hash = sha256(pdf_bytes).hexdigest()` —— 唯一的内容幂等键
3. 落盘命名：`{date}_{title_slug}_{content_hash[:8]}.pdf`（**用 content_hash 而非 url_hash**，确保同 URL 内容更新产生新路径，旧 PDF 文件保留在磁盘审计可追溯）
4. 写盘：`final_path.write_bytes(pdf_bytes)`；若同 content_hash 文件已存在（同内容重复 sync），write_bytes 会幂等覆盖

**为什么不用本地缓存短路**：cninfo 存在"同 URL 内容更新"的真实场景（比如审计后小修订），本地路径短路会导致永远用旧 PDF + 错失更新。带宽代价（每次 sync 都重下整个 in-scope PDF）在 PDF ~1-5MB 量级可接受，换正确性。

#### `notebook_client` (`src/services/notebook_client.py`)
薄包装 `notebooklm-py`，把 RPC 调用收敛在一处：
- `ensure_authenticated() -> bool`：探活，失败抛 `NotebookAuthError`
- `create_notebook(label: str) -> str`：返回 notebook_id
- `add_pdf_source(notebook_id: str, pdf_path: Path) -> str`：返回 source_id
- `configure_persona(notebook_id: str, persona_text: str) -> None`
- `ask(notebook_id: str, question: str) -> {"answer": str, "citations": [...]}`
- `delete_notebook(notebook_id: str) -> None`
- **`delete_source(notebook_id: str, source_id: str) -> None`** —— 用于 source 级补偿（见数据流）

异常模型：
- `NotebookAuthError` → 上层转 stdout JSON 的 `auth_expired`
- `NotebookRpcError` → 单条 skip，记 errors[]
- 其他异常 → 透传

#### `notebook_repository` (`src/repositories/notebook_repository.py`)

```python
class NotebookResearch(Base):
    __tablename__ = "notebook_research"
    notebook_id      = Column(String, primary_key=True)   # NotebookLM 的真实 ID（云端创建后才落库）
    label            = Column(String, nullable=False)
    label_kind       = Column(String, nullable=False)     # "code" | "theme"
    code             = Column(String, nullable=True, index=True)
    persona_set      = Column(Boolean, default=False)
    created_at       = Column(DateTime, server_default=func.now())
    last_synced_at   = Column(DateTime, nullable=True)

class NotebookSource(Base):
    __tablename__ = "notebook_sources"
    notebook_id      = Column(String, ForeignKey("notebook_research.notebook_id"),
                              primary_key=True)
    content_hash     = Column(String, primary_key=True)   # sha256(PDF bytes), 内容幂等键
    source_id        = Column(String, nullable=False)
    title            = Column(String)
    date             = Column(String)
    source_url       = Column(String, index=True)         # 仅审计/溯源用，不参与去重
    code             = Column(String)                      # 主题 notebook 时追溯每份 PDF 来源股票
    added_at         = Column(DateTime, server_default=func.now())
```

**FK 级联说明**：现有 `src/storage.py` 只启用了 `busy_timeout` 和 WAL，**未** `PRAGMA foreign_keys=ON`。本 spec 不引入 PRAGMA 改动（避免影响其他既有表）。`delete()` 通过显式事务里先删 sources 再删 notebook 实现级联，**不依赖 ORM relationship cascade**。

DAO 接口：
- `find_by_code(code: str) -> NotebookResearch | None`
- `find_by_theme(name: str) -> NotebookResearch | None`
- `find_by_id(notebook_id: str) -> NotebookResearch | None`
- `create_active(notebook_id, label, label_kind, code, persona_set)` —— 仅在云端创建成功后调用
- `record_source(notebook_id, content_hash, source_id, title, date, source_url, code)`
- `is_source_synced(notebook_id, content_hash) -> bool`
- `list_all() -> list[NotebookResearch]`
- `delete(notebook_id)` —— **显式实现**，不依赖 cascade：
  ```python
  def delete(self, notebook_id: str) -> None:
      with self.session.begin():
          self.session.execute(
              sa.delete(NotebookSource).where(NotebookSource.notebook_id == notebook_id)
          )
          self.session.execute(
              sa.delete(NotebookResearch).where(NotebookResearch.notebook_id == notebook_id)
          )
  ```

注意：DAO **没有** `get_or_create_*`——上层 handler 显式控制"先云端再本地"的状态机（见数据流），避免本地空主键或孤儿。

#### `notebook_tools` handler (`src/agent/tools/notebook_tools.py`)

5 个 handler，对应 5 个 subcommand。所有 handler 返回 dict（被上层包成 stdout JSON）。

#### CLI 接线（`ai_cli/cli.py`）

加 5 个 subparser：`notebook-init`、`notebook-sync`、`notebook-list`、`notebook-ask`、`notebook-delete`。所有共享现有的 stdout JSON / stderr log / exit code 模型。

`--codes` 与现有 `stock-data --codes 600519,hk00700,AAPL` 保持一致（comma-separated）：

```bash
# 首次：浏览器登录（自动检测 chromium 是否就绪，缺则自动 playwright install）
python -m ai_cli notebook-init

# 单只票（默认每股一 notebook，近 3 年主财报）
python -m ai_cli notebook-sync --codes 600519
python -m ai_cli notebook-sync --codes 600519 --years 5 --all

# 主题 notebook：一条命令把多只票推进同一个 notebook
python -m ai_cli notebook-sync --codes 002594,300750,002460 --notebook-name "新能源车 2026"

# 已有主题 notebook 增量加票（再跑同 notebook-name，已有 source 自动 skip）
python -m ai_cli notebook-sync --codes 002074 --notebook-name "新能源车 2026"

python -m ai_cli notebook-list
python -m ai_cli notebook-ask --code 600519 --q "近 3 年关联交易变化"
python -m ai_cli notebook-ask --notebook-name "新能源车 2026" --q "四家毛利率横向对比"
python -m ai_cli notebook-delete --code 600519
python -m ai_cli notebook-delete --notebook-name "新能源车 2026"
```

**参数校验**：
- `notebook-sync`：`--codes` 必填；多 code（>1）必须给 `--notebook-name`，否则报错 `--notebook-name required when syncing >1 code`
- `notebook-ask` / `notebook-delete`：`--code` 与 `--notebook-name` 二选一（XOR），同时给则报错

#### Skill (`ai_cli/skills/notebook-research/SKILL.md`)

触发词例子：
- "深度研究 600519"
- "建一个白酒板块的 notebook 把茅台五粮液都放进去"
- "把比亚迪近 5 年财报推到 notebook"
- "问 notebook：600519 近 3 年关联交易变化"

调用方式：5 个 subcommand 的范例 + 退出码 + 输出 schema。
红线：A 股 only、cookie 过期要重 init、`notebook-ask` 会消耗 token。

## 数据流

### `notebook-sync --codes <C1[,C2,...]> [--years N] [--all] [--notebook-name X]`

#### Notebook 解析与状态机（关键修复）

`get_or_create_for_*` 已**移除**，handler 显式控制 cloud-first + compensation：

```
def resolve_or_create_notebook(codes, notebook_name) -> NotebookResearch:
    # ── 解析阶段（仅本地查询，不涉及云端）
    if notebook_name:
        nb = repo.find_by_theme(notebook_name)
        if nb: return nb
        label, label_kind, primary_code = notebook_name, "theme", None
    else:
        # 单 code 路径（>1 code 已在校验阶段被拒）
        code = codes[0]
        nb = repo.find_by_code(code)
        if nb: return nb
        label = f"{company_name(code)} ({code})"
        label_kind, primary_code = "code", code

    # ── 创建阶段（cloud-first，本地 row 直到云端确认才落库）
    notebook_id = client.create_notebook(label)        # 云端创建，拿真 id
    try:
        client.configure_persona(notebook_id, persona)
        repo.create_active(notebook_id, label, label_kind,
                           code=primary_code, persona_set=True)
    except Exception as e:
        # 补偿：云端 delete 失败不阻塞抛错，但记日志便于手动清理
        try:
            client.delete_notebook(notebook_id)
        except Exception as cleanup_err:
            logger.error("orphan notebook %s in cloud (cleanup failed: %s)",
                         notebook_id, cleanup_err)
        raise
    return repo.find_by_id(notebook_id)
```

**不变量**：
- 本地 `notebook_research` 行**只在云端创建+persona 配置成功后**才存在（无空主键、无 pending 行）
- 云端 orphan 仅在"补偿删除也失败"的极端情况发生 → 日志告警 + 用户可去 NotebookLM Web UI 手动删

#### 主流程（含多 code）

```
1. parse args；校验 --codes 与 --notebook-name 组合
2. notebook = resolve_or_create_notebook(codes, notebook_name)
3. for each code in codes:                            # 多 code 时主题 notebook 累积
     filings = disclosure_fetcher.list_filings(code, years, only_main=not all_)
     for filing in filings:
         try:
             # 必须先下载才能算 content_hash（不能基于 URL 短路）
             dl = pdf_downloader.download(filing, data/pdfs/{code}/)
             # 内容幂等键：sha256(PDF bytes)，**不是** sha256(url)
             if repo.is_source_synced(notebook.notebook_id, dl.content_hash):
                 skipped += 1
                 continue
             # 上传成功 + 本地记录失败时必须补偿（防云端 orphan source）
             source_id = client.add_pdf_source(notebook.notebook_id, dl.path)
             try:
                 repo.record_source(
                     notebook_id=notebook.notebook_id,
                     content_hash=dl.content_hash,
                     source_id=source_id,
                     title=filing.title, date=filing.date,
                     source_url=filing.url, code=code,
                 )
             except Exception as record_err:
                 try:
                     client.delete_source(notebook.notebook_id, source_id)
                 except Exception as cleanup_err:
                     logger.error(
                         "orphan source %s/%s in cloud (cleanup failed: %s)",
                         notebook.notebook_id, source_id, cleanup_err,
                     )
                 raise record_err
             added += 1
         except (PdfDownloadError, NotebookRpcError) as e:
             errors.append({code, title: filing.title, error: str(e)})
             continue
         except NotebookAuthError:
             # 立刻中止，返回 auth_expired
             return {ok: false, error: "auth_expired",
                     remediation: "run: python -m ai_cli notebook-init",
                     added, skipped, errors}
4. repo.update_last_synced(notebook.notebook_id)
5. return {
     ok: true,
     notebook_id: notebook.notebook_id,
     notebook_url: f"https://notebooklm.google.com/notebook/{notebook.notebook_id}",
     codes, added, skipped, total: added + skipped, errors,
   }
```

**带宽 trade-off**：内容哈希要求"先下载、再算 hash、再查重"，比 URL hash 多耗一次下载。可接受：
- PDF ~1-5 MB，cninfo 国内带宽够
- 增量 sync 实际下载量小（年报每年只新增 1-2 份）
- jittered rate-limit 又顺便保护账号
- **优先正确性**（不漏不重）> 省带宽

### `notebook-ask --code X --q "..."` 或 `--notebook-name X --q "..."`

```
1. resolve notebook_id from code 或 name
2. result = client.ask(notebook_id, q)
3. return {ok: true, notebook_id, answer: result.answer, citations: result.citations}
```

### `notebook-init`

```
1. 预检：playwright chromium 浏览器是否安装
   - 通过 `from playwright.sync_api import sync_playwright; p.chromium.launch(...)` 试启
   - 失败（"Executable doesn't exist"）→ 自动跑安装命令（见下方 stdout 隔离）
   - 自动安装也失败 → return {ok: false, error: "playwright_install_failed",
                             remediation: "manually run: python -m playwright install chromium"}
2. 调 notebooklm-py 的 login 流程（playwright 打开 Chromium）
3. 用户在浏览器登录 Google
4. cookie 存到 notebooklm-py 默认凭据路径
5. 探活：list notebooks → 成功即 OK
6. return {ok: true, message: "logged in", cookie_path: "..."}
```

**stdout 隔离（关键）**：`python -m playwright install chromium` 默认向 stdout/stderr 打下载进度（"Downloading Chromium 119..."）。CLI 的 stdout 单行 JSON 契约要求**绝不能让进度泄到 stdout**。实现要求：

```python
result = subprocess.run(
    [sys.executable, "-m", "playwright", "install", "chromium"],
    capture_output=True,        # 捕获，不继承 fd
    text=True,
    check=False,
)
# 安装过程的 stdout/stderr → 走 logger（最终落到主进程的 stderr，跟 LOG_LEVEL 一致）
if result.stdout:
    logger.info("playwright install stdout: %s", result.stdout)
if result.stderr:
    logger.info("playwright install stderr: %s", result.stderr)
if result.returncode != 0:
    raise PlaywrightInstallError(f"exit {result.returncode}")
```

同样适用：notebooklm-py 内部如有 print 输出（playwright 浏览器打开 / cookie 写入流程），handler 必须用 `contextlib.redirect_stdout(sys.stderr)` 包裹其调用，确保只有最终 `_emit(result_dict)` 写 stdout。

**注意**：playwright 的 Python 包只在 `pip install` 时被装；浏览器二进制要单独 `python -m playwright install chromium`（约 200 MB）。本流程把"浏览器二进制缺失"做成可恢复错误而不是脏栈。

## 错误处理

| 场景 | 行为 | exit code |
|---|---|---|
| 首次未 login → 调 sync/ask | `{error: "auth_required", remediation: "run: python -m ai_cli notebook-init"}` | 1 |
| Cookie 过期 | `{error: "auth_expired", remediation: ...}` | 1 |
| akshare 全部失败 | 复用 `disclosure_tools` 现有错误，透传 | 1 |
| 单条 PDF 下载失败 | skip + `errors[]` 记录，继续 | 0（除非全失败）|
| 单条 NotebookLM upload 失败 | 同上 | 0 |
| `add_pdf_source` 成功 + `record_source` 失败 | 触发 `client.delete_source` 补偿；补偿也失败时记孤儿日志，单条计入 errors[] 继续 | 0（除非全失败） |
| 本地磁盘满/权限 | fail-fast，不部分上传 | 1 |
| `notebook-delete` 找不到 | `{error: "not_found"}` | 1 |
| `notebook-sync` 多 code 但无 `--notebook-name` | `{error: "notebook_name_required"}` | 2 |
| `notebook-ask`/`-delete` 同时给 `--code` + `--notebook-name` | `{error: "code_and_name_mutually_exclusive"}` | 2 |
| Playwright chromium 二进制缺失（`notebook-init`） | 自动 `playwright install chromium`；仍失败 → `{error: "playwright_install_failed", remediation: ...}` | 1 |
| 云端 create 成功 + persona 失败 | 触发补偿删除；如补偿也失败，记录孤儿日志，仍向用户抛错 | 1 |

## 测试策略

### Unit (pytest, 现有 `ai_cli/tests/` 风格)

- `test_disclosure_fetcher.py`：mock akshare → 验证主财报过滤、years 截断、error 透传
- `test_pdf_downloader.py`：mock httpx →
  - **`content_hash` 来自 PDF bytes（不是 URL）**
  - **同 URL、第二次响应不同 bytes → 重新下载 + 新 content_hash + 新文件路径**（不基于本地路径短路）
  - 同 URL、相同 bytes → 同 content_hash + 幂等覆盖到同路径
  - 命名规则：`{date}_{title_slug}_{content_hash[:8]}.pdf`
  - rate limit、重试 2 次
- `test_notebook_client.py`：mock notebooklm-py → 验证异常分类（auth/rpc/other）
- `test_notebook_repository.py`：sqlite 内存库 → 验证 CRUD + **`delete()` 显式删 sources 后删 notebook 的事务顺序**（**不**依赖 ORM cascade，因 PRAGMA foreign_keys 未开）
- `test_notebook_tools.py`：mock 所有 service → 验证每个 handler 的 stdout JSON shape + 错误码；**重点覆盖**：
  - cloud create 成功 + persona 失败 → 补偿 `delete_notebook` 被调用 + 抛错 + 本地无 row
  - **`add_pdf_source` 成功 + `record_source` 失败 → 补偿 `delete_source` 被调用，单条计入 errors[]，整体仍 ok**
  - 补偿 `delete_source` 也失败 → 记 logger.error（捕获日志验证），单条进 errors[]，整体仍 ok
  - 同 URL 不同 PDF 内容（mock 返回不同 bytes）→ 两次 sync 都 added（content_hash 不同）
  - 同 PDF 内容不同 URL → 第二次 sync skipped（content_hash 相同）
  - 多 code 单 notebook-name → 主题 notebook 累积所有 code 的 source
  - 多 code 无 notebook-name → 立刻报错，未触达云端
  - **`notebook-init` 触发 `playwright install` 时 stdout 仍只有最终 JSON（subprocess capture_output 验证）**
- `test_cli_dispatch.py`：argparse 路由 → 验证 5 个 subcommand 正确分发，参数 XOR 校验

### 手动 (`tests/manual/notebook_smoke.md`)

集成测试不自动化（需真 Google 登录）。文档列：
1. `python -m ai_cli notebook-init`：浏览器登录；如首次跑提示 `Executable doesn't exist`，验证 fallback 触发 `playwright install chromium` 自动安装
2. `notebook-sync --codes 600519 --years 1`，看 NotebookLM Web UI 验证 sources 出现
3. `notebook-ask --code 600519 --q "ROE 趋势"`，看是否带 citations
4. 第二次同样 sync，验证 skipped 计数 > 0
5. **多 code 主题 notebook**：`notebook-sync --codes 600519,000858 --notebook-name "白酒 2026"` → 验证两只票的 source 都进同一 notebook
6. **缺 notebook-name 校验**：`notebook-sync --codes 600519,000858`（无 name）→ 验证立刻 exit 2，未触达云端
7. `notebook-delete --code 600519`：验证云端 notebook 消失 + 本地 `notebook_research` 与 `notebook_sources` 行都删除（DAO 显式事务）

## 依赖增量

`requirements.txt`：
```
notebooklm-py>=0.3.4
playwright>=1.40
```

**Playwright 浏览器二进制**：pip 装的是 Python 包，浏览器要单独装：
```bash
python -m playwright install chromium
```

不强制 README 装机步骤里跑这条——`notebook-init` 自己 detect 缺失并自动跑（fail-back 到清晰错误提示）。但 README 安装段会提一句"NotebookLM 后端首次需 ~200 MB chromium 二进制，由 `notebook-init` 自动安装"。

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
| 增量同步幂等性 | **content_hash = sha256(PDF bytes)**（**不是** URL hash）作主键去重 + 单测覆盖（同 URL 不同内容 / 同内容不同 URL 双向）；downloader 强制每次拉远端，不基于本地路径短路 |
| 云端创建 + 本地落库不一致 | 显式 cloud-first 状态机 + 失败补偿删除 + 本地 row 仅在云端确认后落库；补偿失败时记录孤儿日志（自用场景可手动清理） |
| 云端 source 上传 + 本地 record 不一致 | `add_pdf_source` 后 `record_source` 失败 → 补偿 `client.delete_source`；补偿也失败时记孤儿 source 日志 |
| `playwright install` 进度污染 stdout | `subprocess.run(..., capture_output=True)` 隔离；进度写 stderr/logger，stdout 仅由 `_emit` 写最终 JSON |
| Windows 兼容（playwright + 中文） | notebooklm-py 0.3.4 已自动处理 `WindowsSelectorEventLoopPolicy` + `PYTHONUTF8=1`；chromium 二进制在 `notebook-init` 时自动安装 |

## 决策记录

| 决策点 | 选择 | 理由 |
|---|---|---|
| 分析后端 | NotebookLM via notebooklm-py | 用户场景 = 笔记本式深度研究；订阅成本沉没；引用追踪+音频简报独有 |
| CLI 形态 | 投递 + 可选问答（C） | 哲学张力局部化在 `notebook-ask` 一处 |
| Notebook 组织 | 一股一本默认 + 主题 override（C） | 跨公司对比是 NotebookLM 高价值用法 |
| PDF 来源 | akshare 主路径 + cninfo fallback hook（C） | 复用最多；fallback 钩子让后续易加 |
| 新 skill vs 扩展现有 | 新 skill | 现有 `analyze-disclosure` 单一职责（只读 list），不污染 |
| Spec review subagent | 跳过 | 自用工具 ~600 行；用户预先批准跳过 |
| **去重键**（review 修订） | `sha256(PDF bytes)` | URL 不稳定（更正版换 URL；同 URL 内容可能更新），bytes 才是唯一内容幂等键 |
| **notebook 创建状态机**（review 修订） | Cloud-first + 补偿删除 + 本地 row 仅在云端确认后落库 | 避免空主键 / pending row / 孤儿；自用工具可接受补偿失败时的孤儿日志告警 |
| **多 code 单命令**（review 修订） | `--codes` 逗号分隔，与 `stock-data` 一致；多 code 强制 `--notebook-name` | 触发词承诺批量主题 notebook；命令一致性 |
| **DAO 级联删**（review 修订） | 显式事务删 sources 后删 notebook，**不**启用 `PRAGMA foreign_keys=ON` | 不影响其他既有表；不依赖 ORM cascade 边角行为 |
| **Playwright 浏览器二进制**（review 修订） | `notebook-init` 自动 detect 缺失并跑 `playwright install chromium` | 包安装与浏览器二进制是两件事；Python 包 install 不带浏览器 |
| **Downloader 强制远端拉取**（review2 修订） | 不基于本地路径短路；同 URL 内容更新通过 sha256(bytes) 自然识别 | cninfo 存在同 URL 内容修订；本地路径短路会永远用旧 PDF |
| **Source 上传 + 记录原子性**（review2 修订） | `notebook_client.delete_source` 作为 `record_source` 失败时的补偿 | 与 notebook 级补偿对称；防云端 orphan source + 重传 |
| **`playwright install` 输出隔离**（review2 修订） | `subprocess.run(capture_output=True)` + logger 写 stderr | CLI stdout 单行 JSON 契约不能被进度行污染 |
