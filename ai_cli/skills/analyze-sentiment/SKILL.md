---
name: analyze-sentiment
description: 拉 A 股个股的散户情绪代理指标——东财热度排行（stock_hot_rank_em）、雪球粉丝数（stock_xueqiu_hot_follow）、百度股市通看涨/看跌投票（stock_zh_vote_baidu）。当用户问「这只股票散户情绪怎么样 / 雪球热不热 / 东财热度排第几 / 散户看多还是看空 / 是不是被关注度突然飙升」时调用。**不是**深度 NLP——返回的是关注度计数，由 Claude 解读趋势。**不需要 LLM_API_KEY**。港股 / 美股不支持（数据源只覆盖 A 股）。
---

# 散户情绪 / Retail Sentiment

**架构说明**：拉的是关注度计数 + 投票比，**不是**情绪文本分析。Claude 看数字 + 趋势写解读。

## 何时调用

**正向**：
- 「600519 散户情绪怎么样」/「雪球上热不热」
- 「东财热度榜上的位置」
- 「散户看多还是看空」
- 「最近有没有突然被散户盯上」

**不要**：
- 「机构怎么看」→ `analyze-stock --intel` 拿研报新闻
- 「资金流向」→ `analyze-stock` 已有 `capital_flow` slot
- 公告事件 → `analyze-disclosure`

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

$PY -m ai_cli sentiment-data --code 600519
```

每次返回三组信号；每组各自可能是 `{"info": "..."}`（不在榜单）或 `{"error": "..."}`（接口挂了）。

## 退出码

- `0` 成功
- `2` 参数错误
- `3` 依赖缺失（akshare 没装）

## 输出

```json
{
  "ok": true,
  "command": "sentiment-data",
  "code": "600519",
  "as_of": "2026-05-08T14:30:12",
  "signals": {
    "em_hot_rank":      {"rank": 12, "title": "贵州茅台"},
    "xueqiu_followers": {"followers": 354123, "snapshot_at": "2026-05-08"},
    "baidu_vote":       {"看涨": "68%", "看跌": "32%"}
  }
}
```

## 你（Claude）的工作

1. **三个信号串起来读**：
   - 东财热度榜 ≤ 50：散户高度关注；50–200：温热；不在榜：冷
   - 雪球粉丝十万级：明星票；千级：偏冷门
   - 百度看涨 > 70%：散户偏多头；< 30%：偏空头；50% 附近：分歧
2. **关注**度变化比绝对数值更有信号——但本 skill 当前**只给单点快照**，要看趋势让用户连续几天调
3. **散户极端看多 ≠ 该买**——经常是反向指标，结合 `analyze-stock` 的资金流和量价做判断
4. **冷门票的关注度突然飙升**值得留意（可能是题材发酵或庄家拉抬）

### 红线

- ❌ 把投票比当作"准确率"——这只是票数比，不预测涨跌
- ❌ 看到 `info: not in hot rank` 就说"散户不关注"——榜单只取 top
- ❌ 港股 / 美股套这个 skill——所有 signal 都会 error
- ❌ 单点数据下结论"情绪在升温/降温"——这需要两个时点对比，本 skill 没有
