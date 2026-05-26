"""KOL roster for finance research tracking.

Categories follow the original recommendation list:
    live_trading | analyst | individual | contrarian | permabull
"""

from __future__ import annotations

from typing import TypedDict


class XKOL(TypedDict):
    handle: str
    name: str
    category: str
    lang: str
    note: str


class YTChannel(TypedDict):
    handle: str
    name: str
    category: str
    lang: str
    note: str


X_KOLS: list[XKOL] = [
    {
        "handle": "CathieDWood",
        "name": "Cathie Wood",
        "category": "live_trading",
        "lang": "en",
        "note": "ARK Invest founder; growth/tech; weekly transparent holdings",
    },
    {
        "handle": "LizAnnSonders",
        "name": "Liz Ann Sonders",
        "category": "analyst",
        "lang": "en",
        "note": "Schwab chief strategist; macro data + market sentiment",
    },
    {
        "handle": "AnnaEconomist",
        "name": "Anna Wong",
        "category": "analyst",
        "lang": "en",
        "note": "Bloomberg chief US economist; Fed/policy forward look",
    },
    {
        "handle": "rickawsb",
        "name": "Rick大大",
        "category": "individual",
        "lang": "zh",
        "note": "AI semis / advanced node / HBM earnings deep-dives",
    },
    {
        "handle": "raycat2021",
        "name": "徐老猫",
        "category": "individual",
        "lang": "zh",
        "note": "Macro + geo + valuation long threads; data-first",
    },
    {
        "handle": "bboczeng",
        "name": "勃勃OC",
        "category": "individual",
        "lang": "zh",
        "note": "Macro + single-name commentary; humorous tone",
    },
    {
        "handle": "jimcramer",
        "name": "Jim Cramer",
        "category": "contrarian",
        "lang": "en",
        "note": "Mad Money host; widely tracked as a contrarian indicator",
    },
    {
        "handle": "fundstrat",
        "name": "Tom Lee",
        "category": "permabull",
        "lang": "en",
        "note": "Permabull; sentiment thermometer in selloffs",
    },
    # ── Macro / supply-chain structural analysts (English) ──
    # User values these for the framing: "why does this tech matter, which
    # layer of the supply chain gets repriced, which upstream nodes benefit?"
    # Higher per-KOL trust — surface their posts even at low keyword score.
    {
        "handle": "jukan05",
        "name": "Jukan",
        "category": "macro",
        "lang": "en",
        "note": "Citrini Research; tech-supply-chain structural takes (104k)",
    },
    {
        "handle": "LinQingV",
        "name": "Lin Qing",
        "category": "macro",
        "lang": "en",
        "note": "Ex-quant / PM; AI chip design × capital markets (33k)",
    },
    {
        "handle": "zephyr_z9",
        "name": "Zephyr",
        "category": "macro",
        "lang": "en",
        "note": "AI & chips structural takes (142k)",
    },
    {
        "handle": "aleabitoreddit",
        "name": "AleaBit",
        "category": "macro",
        "lang": "en",
        "note": "Ex-WSB; AI/semi supply-chain bottlenecks (275k)",
    },
    {
        "handle": "rwang07",
        "name": "R. Wang",
        "category": "macro",
        "lang": "en",
        "note": "SemiAnalysis analyst; AI infra / semis fundamentals (28k)",
    },
    {
        "handle": "sssjeffpu",
        "name": "Jeff Pu",
        "category": "macro",
        "lang": "en",
        "note": "GF Securities tech research; 20-yr equity analyst (22k)",
    },
]


YOUTUBE_CHANNELS: list[YTChannel] = [
    {
        "handle": "@MeiTouJun",
        "name": "美投讲美股",
        "category": "individual",
        "lang": "zh",
        "note": "Chinese US-stocks channel; macro + single-name + earnings",
    },
    {
        "handle": "@Dinterlolz",
        "name": "DinTer",
        "category": "individual",
        "lang": "zh",
        "note": "2025 live-trading playbook + case studies",
    },
    {
        "handle": "@LucyLu-dt9vh",
        "name": "小鹿看财经",
        "category": "analyst",
        "lang": "zh",
        "note": "Ex-broker macro analyst; independent China/US analysis",
    },
    {
        "handle": "@AswathDamodaranonValuation",
        "name": "Aswath Damodaran",
        "category": "analyst",
        "lang": "en",
        "note": "NYU Stern; corporate finance + valuation models",
    },
]
