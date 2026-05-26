---
name: market-review
description: 复盘当日大盘行情。当用户询问大盘 / 市场情绪 / 复盘 / 明日操作策略 / 今天行情怎么样 / 板块涨跌时调用。CLI 拉指数 + 板块涨跌榜原始数据，复盘叙述与明日策略由调用方（Claude）写出，**不需要 LLM_API_KEY**。支持 A 股（cn）和美股（us）。不要用于单只股票分析（用 analyze-stock）。
---

# 大盘复盘

**架构说明**：与 `analyze-stock` 同思路。CLI 只拉**指数 + 板块**原始数据，**复盘叙述、市场情绪解读、明日策略由你（Claude）写**。

## 何时调用

**正向**：
- 「今天大盘怎么样」
- 「市场情绪如何」
- 「帮我复盘下今天」
- 「明天该怎么操作」
- 「美股昨晚什么情况」（→ `--region us`）

**不要**：
- 用户问的是某只具体股票 → `analyze-stock`

## 调用方式

```bash
python -m ai_cli market-data                          # A 股大盘
python -m ai_cli market-data --region us              # 美股大盘
python -m ai_cli market-data --top-n 15               # 板块榜单条数
python -m ai_cli market-data --commodities            # 附带商品期货（金属+能源）
python -m ai_cli market-data --commodities metals     # 仅金属
```

**何时加 `--commodities`**：用户问到有色 / 贵金属 / 能源类股票或板块时,补一份 SHFE
主连 + COMEX/NYMEX EOD 行情作为基本面锚定。返回的 `commodities.domestic[]` 是国内
盘实时,`commodities.foreign[]` 是外盘最近一根日 K。

预计耗时 5–15 秒。

## 退出码

- `0` 指数 / 板块至少有一项拿到了
- `1` 两个数据源都失败
- `2` 参数错误
- `3` 项目依赖缺失

## 输出

stdout 单行 JSON。完整 schema 见 [`references/output-schema.md`](references/output-schema.md)。

关键字段：`indices.indices[]`（按市场返回主流指数）、`sectors.top_sectors` / `sectors.bottom_sectors`（按涨幅排好的板块榜单）。

## 你（Claude）的工作

写一份**短而精的复盘**，让用户 30 秒看完知道今天大盘什么情况：

1. **盘面温度**：`indices` 主要指数涨跌幅 — 全红 / 全绿 / 分化？沪深 vs 创业 / 科创 谁强？
2. **板块结构**：从 `sectors.top_sectors` 和 `bottom_sectors` 提炼今日热点 / 杀跌板块；判断风格（题材 vs 价值、大盘 vs 小盘）
3. **市场情绪**：基于涨幅强度、量能（`indices[*].amount`）、领涨板块性质给出一句话情绪判断
4. **明日策略**：基于今天的强弱关系给出关注方向
5. **风险提示**：如 `bottom_sectors` 有重要板块杀跌，或指数收线形态破位

详略根据用户问题：

- 「今天大盘怎么样」→ 3-5 句话搞定，给情绪 + 主线
- 「帮我复盘下今天」/「详细分析」→ 上面 5 点全写
- 「明天怎么操作」→ 重点放在第 4 点

## 不要做

- ❌ 直接吐 JSON 给用户
- ❌ 凑字数把每个指数都念一遍
- ❌ `sectors` 已经按涨幅排好了，不要重新算
- ❌ 没有 `errors` 时不要假装出问题；有 `errors` 时如实告知缺失维度
