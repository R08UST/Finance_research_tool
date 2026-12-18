# -*- coding: utf-8 -*-
"""
AkShare fundamental adapter (fail-open).

This adapter intentionally uses capability probing against multiple AkShare
endpoint candidates. It should never raise to caller; partial data is allowed.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

_DIVIDEND_KEYWORD_MAP: Dict[str, List[str]] = {
    "per_share": [
        "每股派息",
        "每股现金红利",
        "每股分红",
        "每股派现",
        "派现(元/股)",
        "派息(元/股)",
        "税前派息(元/股)",
        "现金分红(税前)",
    ],
    "plan_text": [
        "分配方案",
        "分红方案",
        "实施方案",
        "派息方案",
        "方案",
        "预案",
        "方案说明",
    ],
    "ex_dividend_date": ["除权除息日", "除息日", "除权日", "除权除息", "除息日期"],
    "record_date": ["股权登记日", "登记日"],
    "announce_date": ["公告日期", "公告日", "实施公告日", "预案公告日"],
    "report_date": ["报告期", "报告日期", "截止日期", "统计截止日期"],
}


def _safe_float(value: Any) -> Optional[float]:
    """Best-effort float conversion."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    s = str(value).strip().replace(",", "").replace("%", "")
    if not s:
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _safe_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _safe_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    try:
        parsed = pd.to_datetime(value)
    except Exception:
        return None
    if pd.isna(parsed):
        return None
    try:
        return parsed.to_pydatetime()
    except Exception:
        return None


def _normalize_code(raw: Any) -> str:
    s = _safe_str(raw).upper()
    if "." in s:
        s = s.split(".", 1)[0]
    s = re.sub(r"^(SH|SZ|BJ)", "", s)
    return s


def _pick_by_keywords(row: pd.Series, keywords: List[str]) -> Optional[Any]:
    """
    Return first non-empty row value whose column name contains any keyword.
    """
    for col in row.index:
        col_s = str(col)
        if any(k in col_s for k in keywords):
            val = row.get(col)
            if val is not None and str(val).strip() not in ("", "-", "nan", "None"):
                return val
    return None


def _parse_dividend_plan_to_per_share(plan_text: str) -> Optional[float]:
    """Parse per-share cash dividend from Chinese plan text."""
    text = _safe_str(plan_text)
    if not text:
        return None

    for pattern in (
        r"(?:每)?\s*10\s*股?\s*派(?:发)?\s*([0-9]+(?:\.[0-9]+)?)\s*元",
        r"10\s*派\s*([0-9]+(?:\.[0-9]+)?)\s*元",
    ):
        match = re.search(pattern, text)
        if match:
            parsed = _safe_float(match.group(1))
            if parsed is not None and parsed > 0:
                return parsed / 10.0

    match_per_share = re.search(r"每\s*股\s*派(?:发)?\s*([0-9]+(?:\.[0-9]+)?)\s*元", text)
    if match_per_share:
        parsed = _safe_float(match_per_share.group(1))
        if parsed is not None and parsed > 0:
            return parsed
    return None


def _extract_cash_dividend_per_share(row: pd.Series) -> Optional[float]:
    """Extract pre-tax cash dividend per share from a row."""
    plan_text = _safe_str(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["plan_text"]))
    # Keep pre-tax semantics; skip explicit after-tax plans unless pre-tax marker exists.
    if "税后" in plan_text and "税前" not in plan_text and "含税" not in plan_text:
        return None

    direct = _safe_float(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["per_share"]))
    if direct is not None and direct > 0:
        return direct
    return _parse_dividend_plan_to_per_share(plan_text)


def _filter_rows_by_code(df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码", "symbol", "ts_code"))]
    if not code_cols:
        return df

    target = _normalize_code(stock_code)
    for col in code_cols:
        try:
            series = df[col].astype(str).map(_normalize_code)
            filtered = df[series == target]
            if not filtered.empty:
                return filtered
        except Exception:
            continue
    return pd.DataFrame()


def _normalize_report_date(value: Any) -> Optional[str]:
    parsed = _safe_datetime(value)
    return parsed.date().isoformat() if parsed else None


def _build_dividend_payload(
    dividend_df: pd.DataFrame,
    stock_code: str,
    max_events: int = 5,
) -> Dict[str, Any]:
    work_df = _filter_rows_by_code(dividend_df, stock_code)
    if work_df.empty:
        return {}

    now_date = datetime.now().date()
    ttm_start_date = now_date - timedelta(days=365)
    dedupe_keys = set()
    events: List[Dict[str, Any]] = []

    for _, row in work_df.iterrows():
        if not isinstance(row, pd.Series):
            continue
        ex_dt = _safe_datetime(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["ex_dividend_date"]))
        record_dt = _safe_datetime(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["record_date"]))
        announce_dt = _safe_datetime(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["announce_date"]))
        event_dt = ex_dt or record_dt or announce_dt
        if event_dt is None:
            continue
        event_date = event_dt.date()
        if event_date > now_date:
            continue

        per_share = _extract_cash_dividend_per_share(row)
        if per_share is None or per_share <= 0:
            continue

        dedupe_key = (event_date.isoformat(), round(per_share, 6))
        if dedupe_key in dedupe_keys:
            continue
        dedupe_keys.add(dedupe_key)

        events.append(
            {
                "event_date": event_date.isoformat(),
                "ex_dividend_date": ex_dt.date().isoformat() if ex_dt else None,
                "record_date": record_dt.date().isoformat() if record_dt else None,
                "announcement_date": announce_dt.date().isoformat() if announce_dt else None,
                "cash_dividend_per_share": round(per_share, 6),
                "is_pre_tax": True,
            }
        )

    if not events:
        return {}

    events.sort(key=lambda item: item.get("event_date") or "", reverse=True)
    ttm_events: List[Dict[str, Any]] = []
    for item in events:
        event_dt = _safe_datetime(item.get("event_date"))
        if event_dt is None:
            continue
        event_date = event_dt.date()
        if ttm_start_date <= event_date <= now_date:
            ttm_events.append(item)

    return {
        "events": events[:max(1, max_events)],
        "ttm_event_count": len(ttm_events),
        "ttm_cash_dividend_per_share": (
            round(sum(float(item.get("cash_dividend_per_share") or 0.0) for item in ttm_events), 6)
            if ttm_events else None
        ),
        "coverage": "cash_dividend_pre_tax",
        "as_of": now_date.isoformat(),
    }


def _extract_latest_row(df: pd.DataFrame, stock_code: str) -> Optional[pd.Series]:
    """
    Select the most relevant row for the given stock.
    """
    if df is None or df.empty:
        return None

    code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码", "ts_code", "symbol"))]
    target = _normalize_code(stock_code)
    if code_cols:
        for col in code_cols:
            try:
                series = df[col].astype(str).map(_normalize_code)
                matched = df[series == target]
                if not matched.empty:
                    return matched.iloc[0]
            except Exception:
                continue
        return None

    # Fallback: use latest row
    return df.iloc[0]


class AkshareFundamentalAdapter:
    """AkShare adapter for fundamentals, capital flow and dragon-tiger signals."""

    def _call_df_candidates(
        self,
        candidates: List[Tuple[str, Dict[str, Any]]],
    ) -> Tuple[Optional[pd.DataFrame], Optional[str], List[str]]:
        errors: List[str] = []
        try:
            import akshare as ak
        except Exception as exc:
            return None, None, [f"import_akshare:{type(exc).__name__}"]

        for func_name, kwargs in candidates:
            fn = getattr(ak, func_name, None)
            if fn is None:
                continue
            try:
                df = fn(**kwargs)
                if isinstance(df, pd.Series):
                    df = df.to_frame().T
                if isinstance(df, pd.DataFrame) and not df.empty:
                    return df, func_name, errors
            except Exception as exc:
                errors.append(f"{func_name}:{type(exc).__name__}")
                continue
        return None, None, errors

    def get_fundamental_bundle(self, stock_code: str) -> Dict[str, Any]:
        """
        Return normalized fundamental blocks from AkShare with partial tolerance.
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "growth": {},
            "earnings": {},
            "institution": {},
            "source_chain": [],
            "errors": [],
        }

        # Financial indicators
        fin_df, fin_source, fin_errors = self._call_df_candidates([
            ("stock_financial_abstract", {"symbol": stock_code}),
            ("stock_financial_analysis_indicator", {"symbol": stock_code}),
            ("stock_financial_analysis_indicator", {}),
        ])
        result["errors"].extend(fin_errors)
        if fin_df is not None:
            row = _extract_latest_row(fin_df, stock_code)
            if row is not None:
                revenue_yoy = _safe_float(_pick_by_keywords(row, ["营业收入同比", "营收同比", "收入同比", "同比增长"]))
                profit_yoy = _safe_float(_pick_by_keywords(row, ["净利润同比", "净利同比", "归母净利润同比"]))
                roe = _safe_float(_pick_by_keywords(row, ["净资产收益率", "ROE", "净资产收益"]))
                gross_margin = _safe_float(_pick_by_keywords(row, ["毛利率"]))
                report_date = _normalize_report_date(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["report_date"]))
                revenue = _safe_float(_pick_by_keywords(row, ["营业总收入", "营业收入", "营收"]))
                net_profit_parent = _safe_float(_pick_by_keywords(row, ["归母净利润", "母公司股东净利润", "净利润"]))
                operating_cash_flow = _safe_float(
                    _pick_by_keywords(row, ["经营活动产生的现金流量净额", "经营现金流", "经营活动现金流"])
                )
                result["growth"] = {
                    "revenue_yoy": revenue_yoy,
                    "net_profit_yoy": profit_yoy,
                    "roe": roe,
                    "gross_margin": gross_margin,
                }
                financial_report_payload = {
                    "report_date": report_date,
                    "revenue": revenue,
                    "net_profit_parent": net_profit_parent,
                    "operating_cash_flow": operating_cash_flow,
                    "roe": roe,
                }
                if any(v is not None for v in financial_report_payload.values()):
                    result["earnings"]["financial_report"] = financial_report_payload
                result["source_chain"].append(f"growth:{fin_source}")

        # Earnings forecast
        forecast_df, forecast_source, forecast_errors = self._call_df_candidates([
            ("stock_yjyg_em", {"symbol": stock_code}),
            ("stock_yjyg_em", {}),
            ("stock_yjbb_em", {"symbol": stock_code}),
            ("stock_yjbb_em", {}),
        ])
        result["errors"].extend(forecast_errors)
        if forecast_df is not None:
            row = _extract_latest_row(forecast_df, stock_code)
            if row is not None:
                result["earnings"]["forecast_summary"] = _safe_str(
                    _pick_by_keywords(row, ["预告", "业绩变动", "内容", "摘要", "公告"])
                )[:200]
                result["source_chain"].append(f"earnings_forecast:{forecast_source}")

        # Earnings quick report
        quick_df, quick_source, quick_errors = self._call_df_candidates([
            ("stock_yjkb_em", {"symbol": stock_code}),
            ("stock_yjkb_em", {}),
        ])
        result["errors"].extend(quick_errors)
        if quick_df is not None:
            row = _extract_latest_row(quick_df, stock_code)
            if row is not None:
                result["earnings"]["quick_report_summary"] = _safe_str(
                    _pick_by_keywords(row, ["快报", "摘要", "公告", "说明"])
                )[:200]
                result["source_chain"].append(f"earnings_quick:{quick_source}")

        # Dividend details (cash dividend, pre-tax)
        dividend_df, dividend_source, dividend_errors = self._call_df_candidates([
            ("stock_fhps_detail_em", {"symbol": stock_code}),
            ("stock_history_dividend_detail", {"symbol": stock_code, "indicator": "分红", "date": ""}),
            ("stock_dividend_cninfo", {"symbol": stock_code}),
        ])
        result["errors"].extend(dividend_errors)
        if dividend_df is not None:
            dividend_payload = _build_dividend_payload(dividend_df, stock_code, max_events=5)
            if dividend_payload:
                result["earnings"]["dividend"] = dividend_payload
                result["source_chain"].append(f"dividend:{dividend_source}")

        # Institution / top shareholders
        inst_df, inst_source, inst_errors = self._call_df_candidates([
            ("stock_institute_hold", {}),
            ("stock_institute_recommend", {}),
        ])
        result["errors"].extend(inst_errors)
        if inst_df is not None:
            row = _extract_latest_row(inst_df, stock_code)
            if row is not None:
                inst_change = _safe_float(_pick_by_keywords(row, ["增减", "变化", "变动", "持股变化"]))
                result["institution"]["institution_holding_change"] = inst_change
                result["source_chain"].append(f"institution:{inst_source}")

        top10_df, top10_source, top10_errors = self._call_df_candidates([
            ("stock_gdfx_top_10_em", {"symbol": stock_code}),
            ("stock_gdfx_top_10_em", {}),
            ("stock_zh_a_gdhs_detail_em", {"symbol": stock_code}),
            ("stock_zh_a_gdhs_detail_em", {}),
        ])
        result["errors"].extend(top10_errors)
        if top10_df is not None:
            row = _extract_latest_row(top10_df, stock_code)
            if row is not None:
                holder_change = _safe_float(_pick_by_keywords(row, ["增减", "变化", "持股变化", "变动"]))
                result["institution"]["top10_holder_change"] = holder_change
                result["source_chain"].append(f"top10:{top10_source}")

        has_content = bool(result["growth"] or result["earnings"] or result["institution"])
        result["status"] = "partial" if has_content else "not_supported"
        return result

    @staticmethod
    def _parse_fflow_klines(klines: List[str]) -> Optional[Dict[str, Any]]:
        """Parse eastmoney fflow daykline rows into main-force net inflow + order breakdown.

        Each row is CSV:
        日期,主力净流入净额,小单净流入,中单净流入,大单净流入,超大单净流入,
        主力净占比,小单净占比,中单净占比,大单净占比,超大单净占比,收盘价,涨跌幅,...
        col[1] is 主力净流入-净额 (= 大单 + 超大单). Returns the latest day plus
        5d/10d cumulative sums (¥) and latest-day order-size breakdown, or None if
        nothing parseable.
        """
        vals: List[float] = []
        last_parts: List[str] = []
        for row in klines:
            parts = str(row).split(",")
            try:
                vals.append(float(parts[1]))
                last_parts = parts
            except (IndexError, ValueError):
                continue
        if not vals:
            return None

        def _col_float(parts: List[str], idx: int) -> Optional[float]:
            if idx >= len(parts):
                return None
            return _safe_float(parts[idx])

        out: Dict[str, Any] = {
            "main_net_inflow": vals[-1],
            "inflow_5d": sum(vals[-5:]),
            "inflow_10d": sum(vals[-10:]),
        }
        if last_parts and last_parts[0].strip():
            out["latest_date"] = last_parts[0].strip()
        breakdown_cols = (
            ("small_net_inflow", 2),
            ("medium_net_inflow", 3),
            ("large_net_inflow", 4),
            ("super_large_net_inflow", 5),
            ("main_net_inflow_pct", 6),
        )
        for key, idx in breakdown_cols:
            val = _col_float(last_parts, idx)
            if val is not None:
                out[key] = val
        return out

    @staticmethod
    def _to_eastmoney_secid(stock_code: str) -> Optional[str]:
        """Map 6-digit A-share stock or exchange-traded ETF code to EastMoney secid.

        Shanghai (1.): 6xxxxx stocks, 5xxxxx ETFs/funds, 90xxxx B-shares.
        Shenzhen/Beijing (0.): 0xxxxx, 3xxxxx, 15/16/18xxxx ETFs, 4/8/92xxxx BSE.
        """
        code = _normalize_code(stock_code)
        if len(code) != 6 or not code.isdigit():
            return None
        market = "1" if code.startswith(("5", "6", "90")) else "0"
        return f"{market}.{code}"

    def _fetch_main_fund_flow(self, stock_code: str) -> Optional[Dict[str, Any]]:
        """Fetch daily main-force fund flow directly from eastmoney over HTTP.

        akshare's stock_individual_fund_flow hardcodes ``https://push2his.eastmoney.com``,
        which some networks (incl. the WSL host this repo's watch tasks run on) drop at
        the TLS layer with RemoteDisconnected; the same host over http answers fine.
        ponytail: one direct http call beats akshare's drifted https wrapper + its
        5 wrong-signature candidates (individual_fund_flow now requires a `market` arg).
        """
        secid = self._to_eastmoney_secid(stock_code)
        if not secid:
            return None
        try:
            import requests
            resp = requests.get(
                "http://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
                params={
                    "secid": secid,
                    "klt": "101",
                    "lmt": "20",
                    "fields1": "f1,f2,f3,f7",
                    "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=4,
            )
            klines = ((resp.json() or {}).get("data") or {}).get("klines") or []
        except Exception as exc:  # fail-open, never raise to caller
            logger.debug("main fund flow http fetch failed for %s: %s", stock_code, exc)
            return None
        return self._parse_fflow_klines(klines)

    def get_capital_flow(self, stock_code: str, top_n: int = 5) -> Dict[str, Any]:
        """
        Return stock + sector capital flow.
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "stock_flow": {},
            "sector_rankings": {"top": [], "bottom": []},
            "source_chain": [],
            "errors": [],
        }

        stock_flow = self._fetch_main_fund_flow(stock_code)
        if stock_flow is not None:
            result["stock_flow"] = stock_flow
            result["source_chain"].append("capital_stock:push2his_daykline")
        else:
            result["errors"].append("stock_individual_fund_flow:unreachable")

        # ponytail: sector rankings dropped from the hot path. The akshare
        # stock_sector_fund_flow_* endpoints hit push2.eastmoney (realtime), which
        # the WSL watch host blocks — each call takes ~10s to fail via internal
        # retries, blowing the block's timeout budget and discarding the good
        # stock_flow above. Add it back only behind its own working http source.
        has_content = bool(result["stock_flow"])
        result["status"] = "partial" if has_content else "not_supported"
        return result

    def get_dragon_tiger_flag(self, stock_code: str, lookback_days: int = 20) -> Dict[str, Any]:
        """
        Return dragon-tiger signal in lookback window.
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "is_on_list": False,
            "recent_count": 0,
            "latest_date": None,
            "source_chain": [],
            "errors": [],
        }

        df, source, errors = self._call_df_candidates([
            ("stock_lhb_stock_statistic_em", {}),
            ("stock_lhb_detail_em", {}),
            ("stock_lhb_jgmmtj_em", {}),
        ])
        result["errors"].extend(errors)
        if df is None:
            return result

        # Try code filter
        code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码"))]
        target = _normalize_code(stock_code)
        matched = pd.DataFrame()
        for col in code_cols:
            try:
                series = df[col].astype(str).map(_normalize_code)
                cur = df[series == target]
                if not cur.empty:
                    matched = cur
                    break
            except Exception:
                continue
        if matched.empty:
            result["source_chain"].append(f"dragon_tiger:{source}")
            result["status"] = "ok" if code_cols else "partial"
            return result

        date_col = next((c for c in matched.columns if any(k in str(c) for k in ("日期", "上榜", "交易日", "time"))), None)
        parsed_dates: List[datetime] = []
        if date_col is not None:
            for val in matched[date_col].astype(str).tolist():
                try:
                    parsed_dates.append(pd.to_datetime(val).to_pydatetime())
                except Exception:
                    continue
        now = datetime.now()
        start = now - timedelta(days=max(1, lookback_days))
        recent_dates = [d for d in parsed_dates if start <= d <= now]

        result["is_on_list"] = bool(recent_dates)
        result["recent_count"] = len(recent_dates) if recent_dates else int(len(matched))
        result["latest_date"] = max(recent_dates).date().isoformat() if recent_dates else (
            max(parsed_dates).date().isoformat() if parsed_dates else None
        )
        result["status"] = "ok"
        result["source_chain"].append(f"dragon_tiger:{source}")
        return result

    @staticmethod
    def _query_eastmoney_datacenter(
        report_name: str,
        filter_expr: str,
        *,
        sort_columns: Optional[str] = None,
        sort_types: int = -1,
        page_size: int = 10,
        timeout: float = 6.0,
    ) -> Optional[List[Dict[str, Any]]]:
        """Query EastMoney datacenter-web v1 table API (fail-open).

        Returns the list of row dicts (possibly empty when the ticker has no
        records) or ``None`` when the HTTP request / API response fails.
        """
        import requests

        params: Dict[str, Any] = {
            "reportName": report_name,
            "columns": "ALL",
            "filter": filter_expr,
            "pageNumber": 1,
            "pageSize": max(1, int(page_size)),
        }
        if sort_columns:
            params["sortColumns"] = sort_columns
            params["sortTypes"] = sort_types

        try:
            resp = requests.get(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params=params,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=timeout,
            )
            if resp.status_code != 200:
                logger.debug(
                    "eastmoney datacenter %s HTTP %s", report_name, resp.status_code
                )
                return None
            body = resp.json() or {}
        except Exception as exc:  # fail-open
            logger.debug("eastmoney datacenter %s failed: %s", report_name, exc)
            return None

        # code == 9201 ("返回数据为空") is a normal empty result for ineligible tickers.
        if not body.get("success"):
            if body.get("code") == 9201:
                return []
            logger.debug(
                "eastmoney datacenter %s error: code=%s msg=%s",
                report_name, body.get("code"), body.get("message"),
            )
            return None

        data = (body.get("result") or {}).get("data")
        if not isinstance(data, list):
            return []
        return [row for row in data if isinstance(row, dict)]

    @staticmethod
    def _parse_margin_financing_rows(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Parse EastMoney ``RPTA_WEB_RZRQ_GGMX`` margin-financing rows into normalized metrics."""
        valid: List[Tuple[str, Dict[str, Any]]] = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            dt = _normalize_report_date(row.get("DATE"))
            if not dt:
                continue
            valid.append((dt, row))
        if not valid:
            return None

        valid.sort(key=lambda item: item[0], reverse=True)
        latest_date, latest = valid[0]

        history: List[Dict[str, Any]] = []
        for dt, row in valid[:5]:
            history.append({
                "date": dt,
                "margin_balance": _safe_float(row.get("RZYE")),
                "margin_net_buy": _safe_float(row.get("RZJME")),
                "short_balance": _safe_float(row.get("RQYE")),
                "total_balance": _safe_float(row.get("RZRQYE")),
            })

        return {
            "as_of": latest_date,
            "code": _normalize_code(latest.get("SCODE")),
            "name": _safe_str(latest.get("SECNAME")) or None,
            "margin_balance": _safe_float(latest.get("RZYE")),
            "margin_balance_ratio_pct": _safe_float(latest.get("RZYEZB")),
            "margin_balance_chg_pct": _safe_float(latest.get("FIN_BALANCE_GR")),
            "margin_buy": _safe_float(latest.get("RZMRE")),
            "margin_repay": _safe_float(latest.get("RZCHE")),
            "margin_net_buy": _safe_float(latest.get("RZJME")),
            "margin_net_buy_3d": _safe_float(latest.get("RZJME3D")),
            "margin_net_buy_5d": _safe_float(latest.get("RZJME5D")),
            "margin_net_buy_10d": _safe_float(latest.get("RZJME10D")),
            "short_balance": _safe_float(latest.get("RQYE")),
            "short_volume": _safe_float(latest.get("RQYL")),
            "short_net_sell_volume": _safe_float(latest.get("RQJMG")),
            "total_balance": _safe_float(latest.get("RZRQYE")),
            "currency": "CNY",
            "source": "eastmoney:RPTA_WEB_RZRQ_GGMX",
            "history": history,
        }

    def get_margin_financing(self, stock_code: str, limit: int = 10) -> Dict[str, Any]:
        """Fetch recent A-share margin financing & securities lending records (融资融券)."""
        code = _normalize_code(stock_code)
        if len(code) != 6 or not code.isdigit():
            return {"error": f"invalid A-share code for margin financing: {stock_code}"}

        rows = self._query_eastmoney_datacenter(
            "RPTA_WEB_RZRQ_GGMX",
            f'(SCODE="{code}")',
            sort_columns="DATE",
            sort_types=-1,
            page_size=limit,
        )
        if rows is None:
            return {"error": "eastmoney margin financing endpoint unavailable"}
        if not rows:
            return {"info": "no margin financing data (not margin-eligible or unavailable)"}

        parsed = self._parse_margin_financing_rows(rows)
        if parsed is None:
            return {"info": "no parseable margin financing records"}
        return parsed

    @staticmethod
    def _build_etf_dividend_payload(
        rows: List[Dict[str, Any]],
        stock_code: str,
        max_events: int = 8,
        *,
        today: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Parse EastMoney ``RPT_F10_FUND_DIVIDEND`` rows into per-unit ETF cash dividends.

        Unlike A-share stocks (which report per-10-shares ``PRETAX_BONUS_RMB``),
        ETF fund dividends report per-unit cash distribution directly in
        ``DIVIDEND`` / ``UNIT_DIVIDEND`` (no ``/ 10``).
        """
        now_date = (today or datetime.now()).date()
        ttm_start_date = now_date - timedelta(days=365)
        dedupe_keys = set()
        events: List[Dict[str, Any]] = []

        for row in rows or []:
            if not isinstance(row, dict):
                continue
            raw_div = row.get("DIVIDEND")
            per_unit = _safe_float(raw_div)
            if per_unit is None:
                unit_text = _safe_str(row.get("UNIT_DIVIDEND")).replace("元", "").strip()
                per_unit = _safe_float(unit_text)
            if per_unit is None or per_unit <= 0:
                continue

            ex_dt = _safe_datetime(row.get("EXCHANGE_EXDIVIDENDDATE"))
            record_dt = _safe_datetime(row.get("RECORD_DATE_YY"))
            pay_dt = _safe_datetime(row.get("EXCHANGE_PAYDATE"))
            notice_dt = _safe_datetime(row.get("NOTICE_DATE"))
            event_dt = ex_dt or record_dt or notice_dt
            if event_dt is None:
                continue

            event_date = event_dt.date()
            dedupe_key = (event_date.isoformat(), round(per_unit, 6))
            if dedupe_key in dedupe_keys:
                continue
            dedupe_keys.add(dedupe_key)

            events.append({
                "event_date": event_date.isoformat(),
                "ex_dividend_date": ex_dt.date().isoformat() if ex_dt else None,
                "record_date": record_dt.date().isoformat() if record_dt else None,
                "pay_date": pay_dt.date().isoformat() if pay_dt else None,
                "announcement_date": notice_dt.date().isoformat() if notice_dt else None,
                "cash_dividend_per_unit": round(per_unit, 6),
                "upcoming": event_date > now_date,
                "currency": "CNY",
            })

        if not events:
            return {}

        events.sort(key=lambda item: item.get("event_date") or "", reverse=True)
        ttm_events = [
            item for item in events
            if (dt := _safe_datetime(item.get("event_date"))) is not None
            and ttm_start_date <= dt.date() <= now_date
        ]
        upcoming_events = [item for item in events if item.get("upcoming")]

        return {
            "code": _normalize_code(stock_code),
            "events": events[:max(1, max_events)],
            "total_events_fetched": len(events),
            "upcoming_count": len(upcoming_events),
            "ttm_event_count": len(ttm_events),
            "ttm_cash_dividend_per_unit": (
                round(sum(float(item["cash_dividend_per_unit"]) for item in ttm_events), 6)
                if ttm_events else None
            ),
            "coverage": "etf_cash_dividend_per_unit",
            "currency": "CNY",
            "source": "eastmoney:RPT_F10_FUND_DIVIDEND",
            "as_of": now_date.isoformat(),
        }

    def get_etf_dividend(self, stock_code: str, max_events: int = 8) -> Dict[str, Any]:
        """Fetch historical & announced cash dividend distributions for a China ETF."""
        code = _normalize_code(stock_code)
        if len(code) != 6 or not code.isdigit():
            return {"error": f"invalid ETF code for dividend lookup: {stock_code}"}

        rows = self._query_eastmoney_datacenter(
            "RPT_F10_FUND_DIVIDEND",
            f'(SECURITY_CODE="{code}")',
            sort_columns="EXCHANGE_EXDIVIDENDDATE",
            sort_types=-1,
            page_size=max(20, max_events * 2),
        )
        if rows is None:
            return {"error": "eastmoney ETF dividend endpoint unavailable"}
        if not rows:
            return {"code": code, "events": [], "info": "no dividend history for this ETF"}

        payload = self._build_etf_dividend_payload(rows, code, max_events=max_events)
        if not payload:
            return {"code": code, "events": [], "info": "no parseable cash dividend events"}
        return payload
