# ai_cli skills — 多 host plugin 包

本目录下 4 个 skill 文件夹遵循 [Anthropic Agent Skills](https://docs.anthropic.com/en/docs/agents-and-tools/agent-skills) 规范。**整个仓库**通过 repo 根的 manifest（`.claude-plugin/` / `.codex-plugin/` / `.cursor-plugin/` / `.opencode/INSTALL.md` / `gemini-extension.json`）打包为**多 host 兼容的 plugin**，可被以下 agent 一键加载：

| Host | 安装命令 |
|---|---|
| **Claude Code** | `/plugin install daily-stock-analysis@<marketplace>` 或 `/plugin install git+https://github.com/ZhuLinsen/daily_stock_analysis.git` |
| **OpenAI Codex CLI** | `/plugins`（搜索 daily-stock-analysis 安装） |
| **Cursor** | `/add-plugin daily-stock-analysis` |
| **OpenCode** | 把 `"daily-stock-analysis@git+https://github.com/ZhuLinsen/daily_stock_analysis.git"` 加进 `opencode.json` 的 `plugin` 数组（详见 `.opencode/INSTALL.md`） |
| **Gemini CLI** | `gemini extensions install https://github.com/ZhuLinsen/daily_stock_analysis` |

每个 host 的 manifest 都把 `skills` 字段指向 `./ai_cli/skills/`，因此都能找到这 4 个 skill。

## 旧场景仍然可用

| 场景 | 加载方式 |
|---|---|
| **Claude Code（本仓库内开发）** | 通过 git 里 commit 的 `.claude/skills/<name>` 软链接接入（无需 plugin install，clone + cd 即用） |
| **claude.ai 网页（单 skill 上传）** | 上传单个 `.zip`（用 `_package.py` 生成）到 Skills 上传入口 |
| **Anthropic Agent SDK** | 把 skill 文件夹加入 SDK 的 `skill_paths` 配置 |
| **Claude Desktop** | `~/Library/Application Support/Claude/Skills/` 下放置文件夹 |

## 4 个 skill

| 名称 | 触发 | 关键 CLI 命令 |
|---|---|---|
| `analyze-stock` | 个股 / ETF / 基金 分析 | `python -m ai_cli stock-data --codes ...` |
| `market-review` | 大盘复盘 | `python -m ai_cli market-data` |
| `analyze-portfolio` | 持仓 + 风险快照 | `python -m ai_cli portfolio-data` |
| `backtest` | 策略 / 个股回测摘要 | `python -m ai_cli backtest-data ...` |

## 文件夹结构（每个 skill）

```
<skill-name>/
├── SKILL.md                    ← 入口；frontmatter (name + description) + 操作手册
└── references/
    └── <schema>.md             ← 详细 JSON schema，按需 Read 加载
```

`SKILL.md` 是给 Agent 的概览说明（操作手册 + 何时调用 + 如何呈现）。冗长的 JSON schema 拆到 `references/` 目录——Agent 在需要详细字段时 Read 它，平时不占 context。

## ⚠️ 运行时前提

skill zip 是**契约**，不是自包含程序。`SKILL.md` 里的命令（如 `python -m ai_cli stock-data ...`）需要：

1. 项目源码可访问（`daily_stock_analysis` 仓库 clone 到本地）
2. Python 依赖已装：`uv pip install -r requirements.txt`（或 `pip install`）
3. 工作目录是项目根（或 `ai_cli` 在 `PYTHONPATH`）

→ skill 单独上传到 claude.ai 后，Agent 会知道**该调什么命令**，但运行那条命令仍需用户在自己的环境里满足上述条件。这是 Skills 模型的固有限制（Skills 描述行为，不打包运行时）。

## 维护工具

```bash
# 校验 4 个 SKILL.md 的 frontmatter
python ai_cli/skills/_validate.py

# 打成可分发 zip（输出到 ai_cli/skills/_dist/）
python -m ai_cli.skills._package

# 自定义输出路径
python -m ai_cli.skills._package /tmp/skills-out
```

`_validate.py` 检查：
- `name`：lowercase + 数字 + 短横，≤ 64 字符，与目录名一致
- `description`：1-1024 字节（字面 hard limit），并提示 < 100 字节的过简描述

`_package.py` 调用前会先 validate；任意 skill 不合规即中止打包。

## CI 集成

在 `.github/workflows/ci.yml` 的 `ai-governance` job 里追加：

```yaml
- name: Validate Anthropic skills
  run: python ai_cli/skills/_validate.py
```

确保描述长度漂移和命名违规在 PR 阶段就拦下。
