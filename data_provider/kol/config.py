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
        "name": "Serenity",
        "category": "macro",
        "lang": "en",
        "note": "Ex-WSB (formerly AleaBit); AI/semi supply-chain bottlenecks; 最近刷屏",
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
    # ── Semis / memory supply-chain specialists (Chinese) ──
    # User-curated for DRAM / HBM / 存储 industry-chain depth.
    {
        "handle": "octopusycc",
        "name": "大老师",
        "category": "macro",
        "lang": "zh",
        "note": "DRAM 大使；存储周期 / HBM / 国产替代结构性视角",
    },
    {
        "handle": "ShanghaoJin",
        "name": "Herman Jin",
        "category": "macro",
        "lang": "zh",
        "note": "半导体产业链 / 设计 + 制造 + 设备深度",
    },
    {
        "handle": "xiaomustock",
        "name": "川沐 Trumoo",
        "category": "individual",
        "lang": "zh",
        "note": "梭哈存储；存储周期重仓信号 + 实盘观点",
    },
    # ── Trend / live-trading individuals ──
    {
        "handle": "qinbafrank",
        "name": "qinbafrank",
        "category": "individual",
        "lang": "zh",
        "note": "趋势投资；中长线趋势跟踪 + 资产配置视角",
    },
    {
        "handle": "WallStreet0Name",
        "name": "华尔街没有名字",
        "category": "live_trading",
        "lang": "zh",
        "note": "实战系列；主做贵金属 + 原油 / 大宗商品",
    },
    {
        "handle": "3ethtomoon",
        "name": "0xLeaf",
        "category": "live_trading",
        "lang": "zh",
        "note": "实盘交易员；高频交易记录 + 盘感分享",
    },
    {
        "handle": "Remzztrades",
        "name": "Remz",
        "category": "live_trading",
        "lang": "en",
        "note": "杂货铺；多品类实盘 + 短线信号",
    },
    # ── AI / speculation thematic ──
    {
        "handle": "ArtofSpecuycky",
        "name": "Art of Speculation",
        "category": "individual",
        "lang": "zh",
        "note": "AI 题材 + 投机美学；趋势 + 题材轮动",
    },
    {
        "handle": "fi56622380",
        "name": "fin",
        "category": "individual",
        "lang": "en",
        "note": "AI / semis 深度（HBM、Huawei papers、半导体产业链英文长文）",
    },
    # ── Analysts / commentary ──
    {
        "handle": "insane_analyst",
        "name": "Irrational Analysis",
        "category": "analyst",
        "lang": "en",
        "note": "投资分析；半导体 / 科技股深度拆解（Substack 同步）",
    },
    {
        "handle": "LucyBuilding",
        "name": "Lucy L.",
        "category": "individual",
        "lang": "zh",
        "note": "普通人路径；中文个人理财 + 长期投资框架（与 Serenity 互动密切）",
    },
    {
        "handle": "labubu_trader",
        "name": "3X Long Labubu",
        "category": "individual",
        "lang": "en",
        "note": "Meme / 高 beta 投机账号；情绪指标参考",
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
