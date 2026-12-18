# OpenCode 安装指南

## 安装步骤

把下面这一行加到你的 `opencode.json`（项目级或全局）的 `plugin` 数组里：

```json
{
  "plugin": [
    "finance-research-tool@git+<this-repo-url>.git"
  ]
}
```

`opencode.json` 通常在：

- 项目级：`<your-project>/opencode.json`
- 全局：`~/.config/opencode/opencode.json`

重启 OpenCode 后插件会自动安装并注册 `skills/` 下的两层 `fin-*` skill（v0.4）。

## 验证

启动 OpenCode 之后问：

> Tell me about your skills for stock analysis

应当列出 `skills/` 下的 skill：
- **路由入口**：`fin-guide`
- **行情 / 市场**：`fin-stock` / `fin-market`
- **持仓**：`fin-portfolio`
- **回测 / 策略**：`fin-strategy`
- **基本面 / 公告**：`fin-disclosure` / `fin-sentiment` / `fin-voice` / `fin-notebook`
- **估值 / 财报 / 预期**：`fin-valuation` / `fin-earnings` / `fin-estimates` / `fin-quality`
- **美股**：`fin-funda` / `fin-options`
- **严谨性 / 方法论**：`fin-verify` / `fin-bottleneck`

## 排查

启用日志：

```bash
opencode run --print-logs "hello" 2>&1 | grep -i finance-research-tool
```

## 运行时前提

skill 命令统一走 `scripts/fin`（Git Bash / WSL / Linux / macOS）或 `scripts\fin.cmd`（Windows cmd / PowerShell），它锁定仓库根下的 `.venv/bin/python`。OpenCode 装好 plugin 之后，**仍需要在 `Finance_research_tool` 项目仓库内（cwd 在仓库根，且 venv 已按 `pyproject.toml` 安装依赖）才能跑这些命令**。Plugin 只解决"skill 注册"，不解决"Python 包可导入"——这是项目类 plugin 的天花板。

能力自检（离线）：

```bash
scripts/fin capabilities
scripts/fin describe stock-data
scripts/fin doctor --offline
```

## 旧版本清理

如果之前手工放过文件，删掉这些（如有）：

- `~/.config/opencode/plugins/finance-research-tool.js`
- `~/.config/opencode/skills/finance-research-tool`
- `~/.config/opencode/finance-research-tool`
