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

重启 OpenCode 后插件会自动安装并注册 15 个 skill（v0.3）。

## 验证

启动 OpenCode 之后问：

> Tell me about your skills for stock analysis

应当列出 15 个 skill：
- **行情数据**：`analyze-stock` / `market-review`
- **持仓**：`analyze-portfolio`
- **回测 / 策略**：`backtest` / `strategy-analysis`
- **基本面 / 公告**：`analyze-disclosure` / `analyze-sentiment` / `notebook-research`
- **v0.3 新增**：`analyze-estimates` / `analyze-earnings` / `analyze-valuation` / `analyze-voice` / `analyze-funda` / `analyze-options` / `analyze-saas-valuation`

## 排查

启用日志：

```bash
opencode run --print-logs "hello" 2>&1 | grep -i finance-research-tool
```

## 运行时前提

skill 命令是 `python -m ai_cli stock-data ...`。OpenCode 装好 plugin 之后，**仍需要在 `Finance_research_tool` 项目仓库内（cwd 在仓库根，且 venv 已 `pip install -r requirements.txt`）才能跑这些命令**。Plugin 只解决"skill 注册"，不解决"Python 包可导入"——这是项目类 plugin 的天花板。

## 旧版本清理

如果之前手工放过文件，删掉这些（如有）：

- `~/.config/opencode/plugins/finance-research-tool.js`
- `~/.config/opencode/skills/finance-research-tool`
- `~/.config/opencode/finance-research-tool`
