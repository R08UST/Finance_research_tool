# Claude Code Skill 接入设计

- **日期**：2026-04-27
- **作者**：jacky
- **状态**：Draft（待用户确认后进入实施计划）
- **范围**：仅本仓库；不涉及其他项目或共享基础设施

---

## 1. 背景与目标

本仓库（daily_stock_analysis）已有完整的股票分析能力，包含：

- `analyzer_service.py` — 三个函数式入口：`analyze_stock` / `analyze_stocks` / `perform_market_review`
- `main.py` — CLI 入口，输出以日志和 markdown 报告为主
- `server.py` + `api/v1/` — FastAPI REST API
- `apps/dsa-web/` — Web 前端
- 根目录 `SKILL.md` — 一份按 OpenClaw 风格描述的 Python API 文档（外部集成用，与 Claude Code skill 体系不通）
- `.claude/skills/{analyze-issue,analyze-pr,fix-issue}/SKILL.md` — 三个**斜杠命令风格**的协作 skill（用户主动 `/analyze-pr` 触发），用于 issue/PR 工作流，与业务能力无关

**问题**：在 Claude Code 中打开本仓库时，AI 无法通过自然语言（"帮我分析下 600519"）自动调用上述业务能力 — 既没有自动触发的 skill，也没有 AI 友好的 JSON 输出。

**目标**：让本仓库在 Claude Code 中能被自然语言驱动，覆盖个股分析与大盘复盘两个核心场景。

**非目标**：

- 不做 MCP Server（Cursor / Claude Desktop 不在受众内）
- 不做 packaging 改造（`pyproject.toml` `[project]` / entry_points / `pip install -e .` 全部不动）
- 不动现有 `main.py` / `analyzer_service.py` 业务逻辑
- 不接入历史查询、自选股列表、调度、通知等周边能力

---

## 2. 用户画像与场景

**用户**：仓库作者本人 / 团队几人。

**典型对话**：

| 用户输入 | Claude 应触发 |
|---|---|
| "帮我分析下 600519" | analyze-stock skill |
| "看看 hk00700 和 AAPL" | analyze-stock skill（批量） |
| "茅台现在能买吗" | 先识别为 600519，再 analyze-stock |
| "今天大盘怎么样" | market-review skill |
| "帮我复盘下今天" | market-review skill |
| "我以前分析过哪些" | 不触发 skill，直接 sqlite3 查 SQLite |
| "我自选股有哪些" | 不触发 skill，直接 cat .env grep STOCK_LIST |

---

## 3. 总体架构

```
┌─────────────────────────────────────────────────────┐
│  Claude Code（用户对话）                             │
└────────────────┬────────────────────────────────────┘
                 │ 1) 读 skill frontmatter description
                 │    决定调用 analyze-stock / market-review
                 ▼
┌─────────────────────────────────────────────────────┐
│  .claude/skills/<skill-name>/SKILL.md（新建）        │
│  - frontmatter description（自动触发依据）           │
│  - 调用命令模板                                      │
│  - 输出解析与呈现指引                                │
└────────────────┬────────────────────────────────────┘
                 │ 2) Claude 用 Bash 跑命令
                 ▼
┌─────────────────────────────────────────────────────┐
│  scripts/ai_cli.py（新建，~150-180 行）              │
│  argparse 子命令：                                   │
│    analyze-stock --codes A,B,C [--full]              │
│    market-review                                     │
│  统一 JSON → stdout / 日志 → stderr                  │
│  强制 notifier=None（绝不副作用通知）                │
└────────────────┬────────────────────────────────────┘
                 │ 3) 复用现有函数
                 ▼
┌─────────────────────────────────────────────────────┐
│  analyzer_service.py（零改动）                       │
└─────────────────────────────────────────────────────┘
```

### 分层职责

| 层 | 做 | 不做 |
|---|---|---|
| Skill | 何时调、调哪个、如何把 JSON 转给用户看 | 不写业务逻辑 |
| ai_cli.py | 参数解析、调函数、序列化、退出码 | 不重写分析逻辑、不引入新依赖 |
| analyzer_service.py | 业务能力（已存在） | 零改动 |

### 关键决策

1. **新建 `scripts/ai_cli.py` 而非扩展 `main.py --json`**：避免 `main.py` 进一步膨胀（已 34K 行），新文件可独立测试，未来若升级 MCP 直接复用。
2. **JSON 走 stdout / 日志走 stderr**：通过设置 `LOG_LEVEL=WARNING` 抑制 INFO 噪声，让 Claude 用管道直接拿到结构化结果。
3. **2 个 skill（个股 / 大盘），不是 3 个**：单股 vs 多股是同一种用户语义，强行拆分会造成 Claude 触发歧义。
4. **frontmatter 自动触发风格**：与现有 `.claude/skills/` 下斜杠命令风格不同，因为我们要的是"用户说自然语言、Claude 自己决定"，frontmatter 的 description 是唯一选择依据。
5. **不做 packaging**（B1 路线）：不引入 `[project]` 表，不在 PATH 提供 `dsa-ai` 命令；Skill 直接调用 `python scripts/ai_cli.py`。

---

## 4. CLI 命令契约（`scripts/ai_cli.py`）

### 入口

```bash
python scripts/ai_cli.py <subcommand> [options]
```

### 子命令

#### `analyze-stock` — 个股分析（含批量）

```bash
python scripts/ai_cli.py analyze-stock --codes 600519
python scripts/ai_cli.py analyze-stock --codes 600519,hk00700,AAPL
python scripts/ai_cli.py analyze-stock --codes 600519 --full
```

| 参数 | 必填 | 说明 |
|---|---|---|
| `--codes` | 是 | 逗号分隔代码，A 股 / 港股 / 美股 |
| `--full` | 否 | 输出完整 dashboard；默认输出精简摘要 |

#### `market-review` — 大盘复盘

```bash
python scripts/ai_cli.py market-review
```

无参数。

### 共同行为

- JSON 一律输出到 stdout，所有日志走 stderr
- 启动时强制设置 `LOG_LEVEL=WARNING`（环境层），避免 INFO 噪声
- 调用业务函数时强制 `notifier=None`（绝不发通知）
- 持久化照常进行（pipeline 默认行为，写入 SQLite）

### 输出 Schema

#### `analyze-stock` 默认（精简摘要）

```json
{
  "ok": true,
  "command": "analyze-stock",
  "as_of": "2026-04-27T15:00:00+08:00",
  "results": [
    {
      "code": "600519",
      "name": "贵州茅台",
      "core_conclusion": {
        "summary": "短线偏强，可分批介入",
        "signal": "BUY",
        "position_advice": {"action": "加仓", "ratio": 0.3}
      },
      "key_data": {
        "trend": "MA5>MA10>MA20 多头",
        "price_position": "MA5 上方 1.2%",
        "volume": "缩量回踩",
        "chip_concentration": 0.78
      },
      "battle_plan": {
        "buy_zone": [1680, 1695],
        "stop_loss": 1640,
        "take_profit": [1750, 1820]
      }
    }
  ],
  "errors": []
}
```

#### `analyze-stock --full`

`results[].dashboard` 字段直接放完整 `Dashboard.model_dump()`，含 `core_conclusion / data_perspective / intelligence / battle_plan` 全字段。其它字段保持不变。

#### `market-review`

```json
{
  "ok": true,
  "command": "market-review",
  "as_of": "2026-04-27T15:00:00+08:00",
  "report_markdown": "# 今日大盘复盘\n..."
}
```

#### 部分失败

```json
{
  "ok": false,
  "command": "analyze-stock",
  "results": [{"code": "600519", "...": "..."}],
  "errors": [
    {"code": "INVALID_CODE", "stock": "XXX999", "message": "无法识别的股票代码"}
  ]
}
```

`ok = (errors 为空)`；至少一个成功 `→ exit 0`，全部失败才 `exit 1`。

### 退出码

| Code | 含义 |
|---|---|
| 0 | 成功（含部分成功） |
| 1 | 全部失败 / 业务异常 |
| 2 | 参数错误（argparse 默认） |
| 3 | 配置缺失（如 LLM key 未配，启动时校验） |

### 错误处理

- LLM key 缺失 → 启动时 `get_config()` 校验关键 key，缺失则直接 `exit 3` 并在 stderr 输出可操作错误信息
- 单股分析异常被捕获并归入 `errors[]`，不向上抛
- 大盘复盘异常 → `ok=false`、`errors` 含异常摘要、`exit 1`

---

## 5. Skill 文件设计

### 文件布局

```
.claude/skills/
├── analyze-stock/SKILL.md     ← 新建（带 frontmatter，自动触发）
├── market-review/SKILL.md     ← 新建（带 frontmatter，自动触发）
├── analyze-issue/SKILL.md     ← 现有，不动（斜杠命令风格）
├── analyze-pr/SKILL.md        ← 现有，不动
└── fix-issue/SKILL.md         ← 现有，不动
```

根目录 `SKILL.md`（OpenClaw 集成用）保留不动。

### Skill 1 — `.claude/skills/analyze-stock/SKILL.md`

````markdown
---
name: analyze-stock
description: 分析 A 股/港股/美股个股的技术面、消息面、操作建议。
  当用户询问某只股票（或多只）的走势、买卖建议、信号判断、买卖点位时调用。
  支持单股或批量。不要用于大盘整体行情（用 market-review）。
---

# 个股分析

调用本仓库的分析流水线，对指定股票出具技术面 + 消息面 + 战术建议。

## 何时调用

匹配示例：
- "帮我分析下 600519"
- "看看 hk00700 和 AAPL"
- "茅台现在能买吗"（先把名字识别为代码再调）
- "今天我自选股的情况"（先 cat .env 拿 STOCK_LIST 再调）

不要调用：
- 用户问大盘综述 → 用 market-review skill
- 用户只想查历史报告 → 直接 sqlite3 查 data/ 下的 SQLite

## 调用方式

```bash
python scripts/ai_cli.py analyze-stock --codes 600519
python scripts/ai_cli.py analyze-stock --codes 600519,hk00700,AAPL
python scripts/ai_cli.py analyze-stock --codes 600519 --full
```

预计耗时：单股 30-90 秒，N 股线性。Claude 应在调用前提示用户预计等待时间。

## 解析输出

stdout 是 JSON。关键字段：
- ok (bool)
- results[].code / name
- results[].core_conclusion.summary — 一句话结论
- results[].core_conclusion.signal — BUY / HOLD / SELL
- results[].battle_plan.buy_zone / stop_loss / take_profit
- errors[] — 单股失败信息

stderr 是日志，仅在 ok=false 或排查时再看。

## 呈现给用户

默认（精简模式）回复结构：
1. 一句话结论（多股时用列表，每股一行）
2. 核心信号 + 战术点位
3. 失败的股票（如有）

--full 模式：可摘出 data_perspective / intelligence 关键内容补充。

不要复述完整 JSON，不要把所有字段堆成长报告。
````

### Skill 2 — `.claude/skills/market-review/SKILL.md`

````markdown
---
name: market-review
description: 复盘当日大盘行情，输出市场情绪、热点板块、风险提示、明日策略。
  当用户询问大盘行情、市场综述、复盘、明日策略时调用。
  不要用于单只股票分析（用 analyze-stock）。
---

# 大盘复盘

## 何时调用

匹配示例：
- "今天大盘怎么样"
- "市场情绪如何"
- "帮我复盘下今天"
- "明天该怎么操作"

不要调用：
- 用户问的是某只具体股票 → 用 analyze-stock

## 调用方式

```bash
python scripts/ai_cli.py market-review
```

无参数。耗时通常 1-3 分钟（拉数据 + LLM 分析）。Claude 应提前告知用户。

## 解析输出

stdout 是 JSON：
- ok (bool)
- report_markdown — 完整复盘报告（markdown，可直接转给用户）

## 呈现给用户

- 用户问得详细（"复盘"、"详细分析"）→ 直接输出 report_markdown
- 用户问得简短（"今天怎么样"）→ 提取报告首段或核心结论摘要后呈现
````

### 设计要点

1. frontmatter description 必须含正向匹配 + 负向排除，否则 Claude 易误调
2. Skill 教 Claude 如何呈现，而非只丢 JSON 给用户
3. 耗时提示写进 skill，避免用户以为命令卡死
4. 不污染原有 skill 命名空间

---

## 6. 改动清单

### 新建（6 个）

| 文件 | 说明 |
|---|---|
| `scripts/ai_cli.py` | 主 CLI（argparse + 2 子命令 + JSON 序列化 + 退出码） |
| `.claude/skills/analyze-stock/SKILL.md` | 个股分析 skill |
| `.claude/skills/market-review/SKILL.md` | 大盘复盘 skill |
| `tests/test_ai_cli_contract.py` | mock 业务函数，断言 stdout JSON 结构、退出码、stderr 隔离 |
| `tests/test_ai_cli_partial_failure.py` | 部分失败场景 |
| `docs/claude-code-skills.md` | 中文用户文档（主源） |

> 英文镜像 `docs/claude-code-skills_EN.md` 第一版不写，PR 描述中说明原因（按 AGENTS.md 中英文档同步原则）。

### 修改（1 个）

| 文件 | 改动 |
|---|---|
| `docs/CHANGELOG.md` | `[Unreleased]` 段加一行：`- [新功能] 新增 Claude Code 两个自动触发 skill（analyze-stock / market-review），通过 scripts/ai_cli.py 提供 AI 友好的 JSON 接口` |

### 不动（明确列出）

- `main.py`（不加 `--json`）
- `analyzer_service.py`（函数签名不变）
- `pyproject.toml` / `setup.cfg`（不引入 packaging 改造）
- `requirements.txt`（不加新依赖）
- `README.md`（按 AGENTS.md：README 不放细节）
- 现有 `.claude/skills/` 下 3 个 skill
- 根目录 `SKILL.md`
- CI 工作流

---

## 7. 验证矩阵

| 检查项 | 命令 | 强制 |
|---|---|---|
| Python 编译 | `python -m py_compile scripts/ai_cli.py` | 是 |
| 单元测试 | `python -m pytest tests/test_ai_cli_*.py -v` | 是 |
| 全量后端门 | `./scripts/ci_gate.sh` | 是 |
| 端到端冒烟（手动） | `python scripts/ai_cli.py analyze-stock --codes 600519 \| jq .` | 否（手动） |
| Skill 触发冒烟（手动） | 在 Claude Code 里说"分析下 600519" 看是否触发 analyze-stock | 否（手动） |
| CHANGELOG 格式检查 | 确认 `[Unreleased]` 用扁平格式（不加 `### 类目标题`） | 是 |

测试一律 mock `analyze_stock` / `analyze_stocks` / `perform_market_review`，标记 `@pytest.mark.unit`，不依赖网络与 LLM。

---

## 8. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 内部 pipeline 仍可能触发飞书 / Telegram 通知 | ai_cli.py 强制 `notifier=None`；测试断言不触发通知服务 |
| LLM key 未配 → 命令长时间卡顿 | 启动时 `get_config()` 校验关键 key，缺失直接 `exit 3` |
| Claude 误把 analyze-stock 用于大盘场景（或反之） | description 含负向排除 + 手动冒烟两个 skill 同时安装时的真实触发 |
| 现有 INFO/DEBUG 日志意外写到 stdout 污染 JSON | 启动时强制 `LOG_LEVEL=WARNING` + 测试断言 stdout 仅含合法 JSON |
| 未来想升级到 MCP | CLI 输出契约固定后，MCP wrapper 可逐子命令包装，不影响现有 skill |

**回滚**：删除 6 个新建文件 + revert CHANGELOG 那一行即可，零数据库 / 配置 / 依赖影响。

---

## 9. 后续可能演进（不在本次范围）

- **MCP Server 模式**：把 ai_cli.py 的 2 个子命令包成 MCP tools，让 Cursor / Claude Desktop / 其他 Agent 也能用
- **历史查询 skill**：`query-history` 让 AI 能用结构化方式查 SQLite 而非裸 sqlite3
- **流式输出**：单股分析阶段化输出（已抓数据 / LLM 推理中 / 完成）
- **自选股 skill**：基于 `.env` 的 STOCK_LIST 提供"分析全部自选"快捷入口

这些都不动现有契约，等当前版本验证后再迭代。
