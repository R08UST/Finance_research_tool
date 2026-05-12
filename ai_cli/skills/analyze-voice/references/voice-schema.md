# voice-data 输出 schema

## 顶层结构

```jsonc
{
  "ok": true,
  "command": "voice-data",
  "ticker": "NVDA",
  "result": {
    "ticker": "NVDA",
    "market": "cn" | "us" | "hk",
    "days": 14,
    "as_of": "2026-05-12T...",
    "kol_layer": { ... },
    "news_layer": { ... },
    "crowd_layer": { ... },
    "cross_signals": [ ... ]
  }
}
```

## kol_layer

```jsonc
{
  "total_mentions": 12,
  "by_category": {
    "macro": [
      {
        "handle": "jukan05",
        "name": "Jukan",
        "date": "2026-05-10",
        "url": "https://x.com/...",
        "text_excerpt": "AI Didn't Just Create a Chip Shortage. It Created a Customer Hierarchy...",
        "score": 18,
        "actions": ["hbm", "capex", "supply chain", "fab", "foundry"]
      }
    ],
    "analyst": [...],
    "individual": [...],
    "live_trading": [...],
    "contrarian": [...],
    "permabull": [...]
  },
  "supply_chain_keyword_hits": [
    {"keyword": "hbm", "count": 5},
    {"keyword": "fab", "count": 3}
  ],
  "digest_window_days": 14
}
```

或当没有 digest 文件：

```jsonc
{
  "info": "no KOL digest files in last 14 days under data/kol/digest/...",
  "total_mentions": 0,
  "by_category": {},
  "supply_chain_keyword_hits": []
}
```

**`by_category` 类别**（来自 `data_provider/kol/config.py`）：
- `macro`: 结构性供应链分析师（jukan05, LinQingV, zephyr_z9, aleabitoreddit, rwang07, sssjeffpu）
- `analyst`: 卖方策略师（LizAnnSonders, AnnaEconomist）
- `individual`: 个人投资者（rickawsb, raycat2021, bboczeng）
- `live_trading`: 公开持仓更新（CathieDWood）
- `contrarian`: 逆向指标（jimcramer）
- `permabull`: 永远看多（fundstrat / Tom Lee）

`score` 来自 `data_provider/kol/digest.py` 的 `score_tweet`：
`2 × cashtags + sum(action_weights) + naked_tickers_count`。

## news_layer

```jsonc
{
  "items": [
    {"title": "...", "url": "...", "source": "...", "published_at": "..."}
  ],
  "total": 8
}
```

或：

```jsonc
{"error": "news search not available: ..."}
```

## crowd_layer

A 股：

```jsonc
{
  "signals": {
    "em_hot_rank": {"rank": 12, "title": "贵州茅台"} | {"info": "not in current hot rank top list"},
    "xueqiu_followers": {"followers": 354123, "snapshot_at": "..."},
    "baidu_vote": {"看涨": "68%", "看跌": "32%"}
  },
  "label": "noise — confirm only, do not use as signal",
  "source": "akshare:sentiment_tools"
}
```

美股 / 港股：

```jsonc
{
  "info": "crowd layer not yet integrated for US/HK — Reddit/X public search planned for v2",
  "label": "noise — confirm only, do not use as signal"
}
```

## cross_signals

```jsonc
[
  {
    "type": "supply_chain_structural",
    "flag": "structural_take_present",
    "explanation": "5 supply-chain keyword hits across KOL mentions — structural / repricing angle is being discussed"
  },
  {
    "type": "kol_silent_crowd_loud",
    "flag": "coverage_gap_or_noise",
    "kol_mentions": 0,
    "em_hot_rank": 28,
    "explanation": "crowd is paying attention but our trusted KOLs aren't — either roster gap or noise spike."
  },
  {
    "type": "kol_loud_crowd_silent",
    "flag": "early_structural_take",
    "kol_mentions": 8,
    "explanation": "KOLs (esp. macro / supply-chain) talking; crowd hasn't caught up. Possible leading signal."
  },
  {
    "type": "kol_bullish_crowd_bearish",
    "flag": "potential_contrarian",
    "kol_buy_count": 6,
    "kol_sell_count": 1,
    "crowd_bullish_pct": 32,
    "explanation": "KOL lean bullish, crowd lean bearish — divergence."
  }
]
```

**触发阈值**：

| flag | 触发条件 |
|---|---|
| `supply_chain_structural` | `supply_chain_keyword_hits` 总计 ≥ 3 |
| `kol_silent_crowd_loud` | KOL mentions < 2 AND em_hot_rank ≤ 100（A 股） |
| `kol_loud_crowd_silent` | KOL mentions ≥ 5 AND em_hot_rank 缺失（A 股） |
| `kol_bullish_crowd_bearish` | KOL buy actions > sell+1 AND baidu_vote 看涨 < 40%；反之亦然 |

## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功（哪怕 KOL 层是 info 也是 0） |
| 1 | handler 完全报错 |
| 2 | 参数错误（缺 --ticker） |
| 3 | 依赖缺失 |
