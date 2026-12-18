# -*- coding: utf-8 -*-
"""Machine-readable capability discovery for the ``ai_cli`` data-layer CLI.

Everything here is 100% offline: subcommand parameters are introspected from
``ai_cli.cli._build_parser()`` at runtime (single source of truth — no second
hand-maintained parameter table), then enriched with static capability metadata
(category / markets / asset kinds / cost / side effects / network requirement /
common errors & recovery hints).

Used by the ``capabilities``, ``describe`` and ``doctor`` CLI subcommands.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = REPO_ROOT / "skills"
DB_PATH = REPO_ROOT / "data" / "stock_analysis.db"
ENV_PATH = REPO_ROOT / ".env"

CLI_VERSION = "0.4.0"

_ERR_DEP = {
    "code": "DEPENDENCY_MISSING",
    "message": "项目依赖未安装或当前解释器不是 .venv/bin/python",
    "recovery": "在 WSL/Linux 内使用仓库 .venv/bin/python（scripts/fin），并运行 scripts/fin doctor 检查依赖",
}
_ERR_ARGS = {
    "code": "BAD_ARGS",
    "message": "CLI 参数缺失或格式错误（exit 2）",
    "recovery": "运行 scripts/fin describe <subcommand> 查看精确参数；JSON 参数用 @file.json 或 - (stdin)",
}
_ERR_NET = {
    "code": "DATA_SOURCE_FAILED",
    "message": "外部数据源超时 / 限流 / 接口漂移，slot 返回 {\"error\": ...}",
    "recovery": "稍后重试；检查网络/代理；必要时改用备用数据源或 --no-news",
}
_ERR_EMPTY = {
    "code": "NO_DATA",
    "message": "代码无效或所有数据源都失败",
    "recovery": "核对代码格式（A 股 6 位 / 港股 hk00700 / 美股 ticker）；稍后重试",
}


def _meta(
    category: str,
    markets: List[str],
    asset_kinds: List[str],
    cost: str = "low",
    network_required: bool = True,
    side_effects: Optional[List[str]] = None,
    cost_flags: Optional[Dict[str, str]] = None,
    extra_errors: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    errors = [_ERR_ARGS, _ERR_DEP]
    if network_required:
        errors.append(_ERR_NET)
        errors.append(_ERR_EMPTY)
    if extra_errors:
        errors.extend(extra_errors)
    recovery: Dict[str, str] = {}
    for e in errors:
        recovery.setdefault(e["code"], e["recovery"])
    meta: Dict[str, Any] = {
        "category": category,
        "markets": markets,
        "asset_kinds": asset_kinds,
        "cost": cost,
        "side_effects": side_effects or [],
        "network_required": network_required,
        "common_errors": errors,
        "recovery": recovery,
    }
    if cost_flags:
        meta["cost_flags"] = cost_flags
    return meta


_ANY = ["any"]

COMMAND_META: Dict[str, Dict[str, Any]] = {
    "stock-data": _meta(
        "data", ["cn", "hk", "us"], ["stock", "etf", "fund"],
        cost="medium", network_required=True, side_effects=["db_write"],
        cost_flags={"--intel": "high"},
        extra_errors=[{
            "code": "FUND_NO_OHLCV",
            "message": "开放式基金（kind=fund）没有 OHLCV / 技术指标字段",
            "recovery": "只读 info/nav/holdings，不要对 fund 套 MA/MACD/RSI",
        }],
    ),
    "market-data": _meta(
        "data", ["cn", "us"], ["index", "sector", "commodity"],
        cost="medium", network_required=True,
    ),
    "portfolio-data": _meta(
        "portfolio", _ANY, ["stock", "etf", "fund"],
        cost="low", network_required=False, side_effects=[],
        extra_errors=[{
            "code": "EMPTY_PORTFOLIO",
            "message": "项目里没有录入持仓（account_count == 0）",
            "recovery": "先在项目 PortfolioService / 配置中录入持仓与成本",
        }],
    ),
    "backtest-data": _meta(
        "analysis", _ANY, ["stock", "etf"],
        cost="low", network_required=False, side_effects=[],
        extra_errors=[{
            "code": "NO_BACKTEST_RUN",
            "message": "result 为 {\"info\": ...} 表示还没跑过回测（只读，不触发新回测）",
            "recovery": "通过 BacktestService / api/v1/backtest 或 main.py --backtest 运行后再查",
        }],
    ),
    "strategy-analyze": _meta(
        "analysis", ["cn", "hk", "us"], ["stock", "etf"],
        cost="medium", network_required=True, side_effects=["db_write"],
    ),
    "disclosure-data": _meta(
        "data", ["cn"], ["stock"],
        cost="low", network_required=True,
        extra_errors=[{
            "code": "MARKET_NOT_SUPPORTED",
            "message": "仅支持 A 股公告（巨潮披露）",
            "recovery": "港股/美股改用 stock-data --intel 或 funda-data（美股 SEC）",
        }],
    ),
    "sentiment-data": _meta(
        "data", ["cn"], ["stock"],
        cost="low", network_required=True,
        extra_errors=[{
            "code": "MARKET_NOT_SUPPORTED",
            "message": "仅支持 A 股散户情绪代理",
            "recovery": "美股/港股关注度用 voice-data（KOL × News 层）",
        }],
    ),
    "estimate-data": _meta(
        "analysis", ["cn", "hk", "us"], ["stock"],
        cost="medium", network_required=True,
    ),
    "earnings-data": _meta(
        "analysis", ["cn", "hk", "us"], ["stock"],
        cost="medium", network_required=True,
    ),
    "valuation-data": _meta(
        "valuation", ["cn", "hk", "us"], ["stock"],
        cost="medium", network_required=True,
    ),
    "voice-data": _meta(
        "analysis", ["cn", "hk", "us"], ["stock", "theme"],
        cost="medium", network_required=True,
    ),
    "funda-data": _meta(
        "data", ["us"], ["stock"],
        cost="low", network_required=True,
        extra_errors=[{
            "code": "MARKET_NOT_SUPPORTED",
            "message": "SEC EDGAR 仅覆盖美股",
            "recovery": "A 股财报走 notebook-research / disclosure-data；港股看披露易",
        }],
    ),
    "options-data": _meta(
        "analysis", ["us"], ["option", "stock"],
        cost="medium", network_required=True,
        extra_errors=[{
            "code": "MARKET_NOT_SUPPORTED",
            "message": "期权链数据仅覆盖美股",
            "recovery": "A 股 / 港股期权不在本工具覆盖范围",
        }],
    ),
    "saas-valuation-data": _meta(
        "valuation", ["us"], ["stock"],
        cost="high", network_required=True,
    ),
    "twstock-data": _meta(
        "data", ["tw"], ["stock"],
        cost="low", network_required=True,
        extra_errors=[{
            "code": "MARKET_NOT_SUPPORTED",
            "message": "twstock-data 仅覆盖台股（TWSE / TPEx，4 位代码）",
            "recovery": "A 股走 stock-data / disclosure-data，美股走 stock-data / funda-data",
        }],
    ),
    "verify-data": _meta(
        "rigor", _ANY, _ANY,
        cost="low", network_required=False,
        extra_errors=[{
            "code": "REPORT_READ_FAILED",
            "message": "audit-report 模式下 --report 文件不存在或不是 UTF-8 Markdown",
            "recovery": "检查 --report 路径；verdict 用 --results @file.json 传入验算结果",
        }],
    ),
    "quality-screen-data": _meta(
        "analysis", ["cn", "hk", "us"], ["stock"],
        cost="high", network_required=True,
    ),
    "notebook-init": _meta(
        "notebook", _ANY, _ANY,
        cost="medium", network_required=True,
        side_effects=["browser_login"],
    ),
    "notebook-sync": _meta(
        "notebook", ["cn"], ["stock"],
        cost="high", network_required=True,
        side_effects=["external_upload", "db_write"],
    ),
    "notebook-list": _meta(
        "notebook", _ANY, _ANY,
        cost="low", network_required=False,
    ),
    "notebook-ask": _meta(
        "notebook", ["cn"], ["stock"],
        cost="medium", network_required=True, side_effects=["db_write"],
    ),
    "notebook-delete": _meta(
        "notebook", ["cn"], ["stock"],
        cost="low", network_required=True,
        side_effects=["external_delete", "db_write"],
    ),
    "capabilities": _meta(
        "meta", _ANY, _ANY,
        cost="low", network_required=False,
    ),
    "describe": _meta(
        "meta", _ANY, _ANY,
        cost="low", network_required=False,
    ),
    "doctor": _meta(
        "meta", _ANY, _ANY,
        cost="low", network_required=False,
    ),
    "bundle": _meta(
        "data", ["cn", "hk", "us"], ["stock", "etf", "fund"],
        cost="medium", network_required=True, side_effects=["db_write"],
        cost_flags={"--profile deep": "high"},
    ),
}

CATEGORIES = ("data", "analysis", "valuation", "rigor", "portfolio", "notebook", "meta")


def _cli_version() -> str:
    # Keep capabilities/doctor consistent with the shipped manifest version.
    return CLI_VERSION


def _load_bundle_profiles() -> List[Dict[str, Any]]:
    """Return profile metadata without triggering heavy imports."""
    try:
        from src.services.bundle_service import PROFILES, profile_descriptions
        return profile_descriptions()
    except Exception:  # noqa: BLE001
        return []


def _introspect_parser() -> Tuple[argparse.ArgumentParser, Dict[str, Any], Dict[str, str]]:
    from ai_cli import cli as _cli

    parser = _cli._build_parser()
    choices: Dict[str, Any] = {}
    helps: Dict[str, str] = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            choices = dict(action.choices)
            for ca in getattr(action, "_choices_actions", []) or []:
                helps[ca.dest] = ca.help or ""
            break
    return parser, choices, helps


def _param_schema(subparser: argparse.ArgumentParser) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for action in subparser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        flags = list(action.option_strings or [])
        if not flags:
            name = action.dest
            flags = [name]
        type_name = "str"
        if action.type is not None:
            type_name = getattr(action.type, "__name__", str(action.type))
        default = action.default
        if default is argparse.SUPPRESS:
            default = None
        choices = list(action.choices) if action.choices is not None else None
        out.append({
            "name": action.dest,
            "flags": flags,
            "type": type_name,
            "default": default if isinstance(default, (str, int, float, bool, type(None))) else str(default),
            "required": bool(getattr(action, "required", False)),
            "choices": [str(c) for c in choices] if choices is not None else None,
            "nargs": action.nargs if isinstance(action.nargs, (int, str)) else None,
            "help": (action.help or "").strip(),
        })
    return out


def _examples_for(name: str) -> List[str]:
    examples = {
        "stock-data": [
            "scripts/fin stock-data --codes 600519 --no-news",
            "scripts/fin bundle --profile snapshot --codes 600519",
        ],
        "market-data": ["scripts/fin market-data --region cn --top-n 10"],
        "portfolio-data": ["scripts/fin portfolio-data"],
        "backtest-data": ["scripts/fin backtest-data --list-strategies"],
        "strategy-analyze": [
            "scripts/fin strategy-analyze --list-strategies",
            "scripts/fin strategy-analyze --code 600519 --strategy chan_theory",
        ],
        "disclosure-data": ["scripts/fin disclosure-data --code 600519 --days 90"],
        "sentiment-data": ["scripts/fin sentiment-data --code 600519"],
        "estimate-data": ["scripts/fin estimate-data --code 600519"],
        "earnings-data": ["scripts/fin earnings-data --code 600519"],
        "valuation-data": ["scripts/fin valuation-data --code 600519"],
        "voice-data": ["scripts/fin voice-data --ticker NVDA --days 14"],
        "funda-data": ["scripts/fin funda-data --ticker NVDA --limit 10"],
        "options-data": ["scripts/fin options-data --ticker AAPL --strategy covered_call --strike 200"],
        "saas-valuation-data": ["scripts/fin saas-valuation-data --ticker CRM"],
        "twstock-data": [
            "scripts/fin twstock-data --code 2330 --action revenue --months 13",
            "scripts/fin twstock-data --code 2317 --action all",
            "scripts/fin twstock-data --search 台積",
        ],
        "verify-data": [
            "scripts/fin verify-data --mode cross-validate --field revenue --values @values.json",
            "echo '{\"年报\":7518,\"Yahoo\":7500}' | scripts/fin verify-data --mode cross-validate --field revenue --values -",
            "scripts/fin verify-data --mode audit-report --audit-action extract --report watchlist/601689_拓普集团.md",
            "scripts/fin verify-data --mode terminal-value --roic 0.20 --g 0.04 --r 0.10 --mcap 1000 --terminal-profit 120",
        ],
        "quality-screen-data": ["scripts/fin quality-screen-data --codes 600519,000858"],
        "notebook-init": ["scripts/fin notebook-init"],
        "notebook-sync": ["scripts/fin notebook-sync --codes 600519 --years 3"],
        "notebook-list": ["scripts/fin notebook-list"],
        "notebook-ask": ["scripts/fin notebook-ask --code 600519 --q \"近 3 年 ROE 趋势\""],
        "notebook-delete": ["scripts/fin notebook-delete --code 600519"],
        "capabilities": ["scripts/fin capabilities", "scripts/fin capabilities --category data"],
        "describe": ["scripts/fin describe stock-data"],
        "doctor": ["scripts/fin doctor --offline"],
        "bundle": [
            "scripts/fin bundle --profile snapshot --codes 600519",
            "scripts/fin bundle --profile watch --codes 002050 --detail summary --out bundle.json",
        ],
    }
    return examples.get(name, [f"scripts/fin {name}"])


def list_commands(category: Optional[str] = None) -> List[Dict[str, Any]]:
    """Build capability records for all parser subcommands."""
    _parser, choices, helps = _introspect_parser()
    out: List[Dict[str, Any]] = []
    for name, sub in choices.items():
        meta = dict(COMMAND_META.get(name, _meta(
            "meta", _ANY, _ANY, cost="low", network_required=False,
        )))
        if category is not None and meta.get("category") != category:
            continue
        rec: Dict[str, Any] = {
            "name": name,
            "help": (helps.get(name) or sub.description or "").strip(),
            **meta,
            "parameters": _param_schema(sub),
            "examples": _examples_for(name),
        }
        out.append(rec)
    return out


def get_capabilities(category: Optional[str] = None) -> Dict[str, Any]:
    commands = list_commands(category=category)
    profiles = _load_bundle_profiles()
    payload: Dict[str, Any] = {
        "ok": True,
        "command": "capabilities",
        "version": _cli_version(),
        "categories": list(CATEGORIES),
        "count": len(commands),
        "commands": commands,
        "bundles": {
            "command": "bundle",
            "profiles": profiles,
            "detail_levels": ["summary", "evidence", "full"],
        },
        "executors": {
            "bash": "scripts/fin",
            "windows_cmd": "scripts\\fin.cmd",
            "powershell": ".\\scripts\\fin.cmd",
        },
        "errors": [],
    }
    if category is not None:
        payload["category"] = category
    return payload


def available_commands() -> List[str]:
    _parser, choices, _helps = _introspect_parser()
    return list(choices.keys())


def describe_command(name: str) -> Optional[Dict[str, Any]]:
    if not name:
        return None
    _parser, choices, helps = _introspect_parser()
    if name not in choices:
        return None
    sub = choices[name]
    meta = dict(COMMAND_META.get(name, _meta(
        "meta", _ANY, _ANY, cost="low", network_required=False,
    )))
    profiles = []
    try:
        from src.services.bundle_service import PROFILES
        for pname, spec in PROFILES.items():
            if name == "bundle" or name in spec.get("slots", []):
                profiles.append(pname)
    except Exception:  # noqa: BLE001
        profiles = []
    return {
        "ok": True,
        "command": "describe",
        "subcommand": name,
        "help": (helps.get(name) or sub.description or "").strip(),
        "usage": _usage_for(name, sub),
        **meta,
        "parameters": _param_schema(sub),
        "examples": _examples_for(name),
        "related_bundle_profiles": profiles,
        "errors": [],
    }


def _usage_for(name: str, sub: argparse.ArgumentParser) -> str:
    parts = ["scripts/fin", name]
    for p in _param_schema(sub):
        flag = p["flags"][0]
        if p["required"]:
            parts.append(f"{flag} <{p['name']}>")
        elif p["default"] is False and p["type"] == "str" and p["flags"][0].startswith("--"):
            # store_true flags
            if p["help"]:
                parts.append(f"[{flag}]")
        elif p["flags"][0].startswith("--"):
            parts.append(f"[{flag} <{p['name']}>]")
        else:
            parts.append(f"<{p['name']}>")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------

_DEP_SPECS = [
    ("pandas", "pandas", True),
    ("numpy", "numpy", True),
    ("yaml", "PyYAML", True),
    ("sqlalchemy", "sqlalchemy", True),
    ("akshare", "akshare", False),
    ("yfinance", "yfinance", False),
    ("efinance", "efinance", False),
]


def _dep_check() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for module, dist, core in _DEP_SPECS:
        available = False
        version = None
        try:
            available = importlib.util.find_spec(module) is not None
        except Exception:  # noqa: BLE001
            available = False
        if available:
            try:
                version = importlib.metadata.version(dist)
            except Exception:  # noqa: BLE001
                version = None
        out[module] = {
            "available": available,
            "version": version,
            "required": core,
            "status": "ok" if available else ("missing" if core else "optional_missing"),
        }
    return out


def _db_check() -> Dict[str, Any]:
    if not DB_PATH.is_file():
        return {"path": str(DB_PATH), "exists": False, "status": "missing",
                "size_bytes": None, "tables": []}
    info: Dict[str, Any] = {
        "path": str(DB_PATH),
        "exists": True,
        "size_bytes": DB_PATH.stat().st_size,
        "tables": [],
    }
    try:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            info["tables"] = [r[0] for r in rows]
        finally:
            con.close()
        info["status"] = "ok"
    except Exception as exc:  # noqa: BLE001
        info["status"] = "error"
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def _parse_env_keys(text: str) -> List[str]:
    keys: List[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[len("export "):].strip()
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=", s)
        if m:
            keys.append(m.group(1))
    return keys


def _env_check() -> Dict[str, Any]:
    """Report .env existence and KEY NAMES only — never read/emit values."""
    if not ENV_PATH.is_file():
        return {"path": str(ENV_PATH), "exists": False, "status": "missing", "keys": [], "count": 0}
    try:
        text = ENV_PATH.read_text(encoding="utf-8", errors="replace")
        keys = _parse_env_keys(text)
        return {
            "path": str(ENV_PATH),
            "exists": True,
            "status": "ok",
            "keys": keys,
            "count": len(keys),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "path": str(ENV_PATH),
            "exists": True,
            "status": "error",
            "keys": [],
            "count": 0,
            "error": f"{type(exc).__name__}",
        }


def _skills_check() -> Dict[str, Any]:
    if not SKILLS_ROOT.is_dir():
        return {"path": str(SKILLS_ROOT), "exists": False, "status": "missing",
                "skill_count": 0, "fin_skills": []}
    fin_skills = sorted(
        p.name for p in SKILLS_ROOT.iterdir()
        if p.is_dir() and p.name.startswith("fin-") and (p / "SKILL.md").is_file()
    )
    return {
        "path": str(SKILLS_ROOT),
        "exists": True,
        "status": "ok",
        "skill_count": len(fin_skills),
        "fin_skills": fin_skills,
    }


def _python_check() -> Dict[str, Any]:
    info_ver = sys.version_info
    venv_python = REPO_ROOT / ".venv" / "bin" / "python"
    in_venv = bool(sys.prefix != sys.base_prefix) or (".venv" in sys.executable.replace("\\", "/"))
    ok = (info_ver.major, info_ver.minor) >= (3, 10)
    venv_version = None
    venv_exists = venv_python.is_file()
    if venv_exists:
        try:
            proc = subprocess.run(
                [str(venv_python), "--version"],
                capture_output=True, text=True, timeout=5,
            )
            ver_text = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()
            m = re.search(r"(\d+\.\d+\.\d+)", ver_text)
            venv_version = m.group(1) if m else None
        except Exception:  # noqa: BLE001
            venv_version = None
    return {
        "executable": sys.executable,
        "version": sys.version.split()[0],
        "required": ">=3.10",
        "in_venv": in_venv,
        "repo_venv_python_exists": venv_exists,
        "repo_venv_python_version": venv_version,
        "status": "ok" if ok else "error",
    }


def run_doctor(offline: bool = True) -> Dict[str, Any]:
    python_info = _python_check()
    deps = _dep_check()
    db = _db_check()
    env = _env_check()
    skills = _skills_check()

    core_deps_ok = all(d["available"] for d in deps.values() if d["required"])
    ok = (
        python_info["status"] == "ok"
        and core_deps_ok
        and skills["status"] == "ok"
        and db["status"] in ("ok", "missing")
        and env["status"] in ("ok", "missing")
    )
    warnings: List[str] = []
    if not python_info["in_venv"] or not python_info["repo_venv_python_exists"]:
        warnings.append("当前解释器不是仓库 .venv/bin/python（请通过 scripts/fin 调用）")
    missing_optional = [k for k, v in deps.items() if v["status"] == "optional_missing"]
    if missing_optional:
        warnings.append("未安装可选数据源依赖: " + ", ".join(missing_optional))
    if db["status"] == "missing":
        warnings.append("data/stock_analysis.db 不存在（首次运行会创建）")
    if env["status"] == "missing":
        warnings.append(".env 不存在（持仓 / 搜索等可选配置未设置）")

    return {
        "ok": ok,
        "command": "doctor",
        "offline": bool(offline),
        "version": _cli_version(),
        "checks": {
            "python": python_info,
            "dependencies": deps,
            "database": db,
            "env": env,
            "skills": skills,
        },
        "warnings": warnings,
        "errors": [] if ok else [{
            "code": "DOCTOR_FAILED",
            "message": "基础环境检查未通过",
            "recovery": "查看 checks 中 status != ok 的项；在 WSL 内确认 .venv 与仓库 skills/ 目录",
        }],
    }
