# `market-data` output schema

```jsonc
{
  "ok": true,
  "command": "market-data",
  "as_of": "...",
  "region": "cn",
  "indices": {
    "indices_count": N,
    "indices": [
      {"code", "name", "price", "change_pct", "open", "high", "low",
       "volume", "amount"},
      ...   // 上证 / 深证 / 创业板 / 科创板 / 沪深300 等
    ]
  },
  "sectors": {
    "top_sectors":    [{"name", "change_pct", "leader_stock", ...}, ...],
    "bottom_sectors": [{"name", "change_pct", ...}, ...]
  },
  "errors": []
}
```

`indices` 或 `sectors` 任一可能是 `{"error": "..."}`（极少见，数据源全挂时）。两个都 error 时 exit 1，单个 error 时仍 exit 0、ok=false。
