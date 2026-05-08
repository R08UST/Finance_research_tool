# notebook-research 手动 smoke 测试

集成测试不自动化（需真 Google 登录）。每次升级 notebooklm-py 或大改 sync 流程后跑一遍。

## 准备

```bash
python -m ai_cli notebook-init
```

首次运行会：
1. 检测 Chromium 二进制是否就绪
2. 缺失则自动跑 `python -m playwright install chromium`（约 200 MB，5-10 分钟）
3. 启动 Chromium 让你登录 Google
4. cookie 落到 notebooklm-py 默认凭据路径

## 测试步骤

### 1. 单只票同步

```bash
python -m ai_cli notebook-sync --codes 600519 --years 1
```

打开 https://notebooklm.google.com/ 验证：notebook "贵州茅台 (600519)" 出现，sources 列表里能看到近 1 年的财报 PDF。

### 2. 增量幂等

立刻再跑一次同样的命令。

```bash
python -m ai_cli notebook-sync --codes 600519 --years 1
```

stdout JSON 中 `skipped` 应大于 0、`added` 应为 0。

### 3. 问答（含引用）

```bash
python -m ai_cli notebook-ask --code 600519 --q "近 3 年 ROE 趋势"
```

返回的 JSON `citations` 字段应非空。

### 4. 主题 notebook

```bash
python -m ai_cli notebook-sync --codes 600519,000858 --notebook-name "白酒 2026"
```

NotebookLM 网页应出现新 notebook "白酒 2026"，包含两家公司的财报。

### 5. 缺 --notebook-name 校验

```bash
python -m ai_cli notebook-sync --codes 600519,000858
```

应立刻退出 2，错误 JSON 包含 `notebook_name_required`，且**未触达云端**（NotebookLM 网页没有新建 notebook）。

### 6. stdout 隔离

第一次跑 `notebook-init`（chromium 缺失场景）时：

```bash
python -m ai_cli notebook-init | jq .
```

`jq` 应能成功 parse（即 stdout 是单行合法 JSON，没有 playwright install 进度污染）。

### 7. 删除

```bash
python -m ai_cli notebook-delete --code 600519
```

NotebookLM 网页 notebook 消失；`notebook-list` 不再列出该 code。
