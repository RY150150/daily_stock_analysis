# -*- coding: utf-8 -*-
"""Direct A-share data adapter derived from the a-stock-data skill.

The skill provides script-style snippets for several public A-share endpoints.
This module turns the first-phase subset into fail-open, testable helpers that
can be consumed by the existing fundamental context and Agent tool layers.
"""

from __future__ import annotations

import logging
import math
import json
import os
import random
import re
import time
import urllib.request
import uuid
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Optional

import pandas as pd
import requests

logger = logging.getLogger(__name__)

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT_API = "https://reportapi.eastmoney.com/report/list"
REPORT_PDF_TEMPLATE = "https://pdf.dfcfw.com/pdf/H3_{info_code}_1.pdf"

_CNINFO_ORGID_MAP: Dict[str, str] = {}


def normalize_a_share_code(stock_code: Any) -> str:
    """Normalize common A-share code formats to a plain 6-digit code."""
    code = str(stock_code or "").strip().upper()
    if "." in code:
        left, right = code.split(".", 1)
        if right in {"SH", "SZ", "BJ"}:
            code = left
        elif left in {"SH", "SZ", "BJ"}:
            code = right
    for prefix in ("SH", "SZ", "BJ"):
        if code.startswith(prefix):
            code = code[len(prefix):]
            break
    return code


def is_a_share_stock(stock_code: Any) -> bool:
    """Return True for mainland A-share individual stock codes."""
    code = normalize_a_share_code(stock_code)
    if not (code.isdigit() and len(code) == 6):
        return False
    # Exclude common ETF/fund/index prefixes.
    if code.startswith(("15", "16", "18", "50", "51", "52", "56", "58", "159")):
        return False
    return code.startswith(("0", "2", "3", "4", "6", "8", "9"))


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            if math.isnan(float(value)):
                return None
        except (TypeError, ValueError):
            return None
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "")
    if text in {"", "-", "--", "None", "nan"}:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> Optional[int]:
    parsed = _safe_float(value)
    return int(parsed) if parsed is not None else None


def _first_present(row: Any, keywords: List[str]) -> Any:
    if row is None:
        return None
    for col in getattr(row, "index", []):
        col_text = str(col)
        if any(keyword in col_text for keyword in keywords):
            value = row.get(col)
            if value is not None and str(value).strip() not in {"", "-", "--", "nan", "None"}:
                return value
    return None


def _strip_html(value: Any) -> str:
    return re.sub(r"<[^>]+>", "", str(value or "")).strip()


class EastMoneyClient:
    """Small thread-safe EastMoney HTTP client with serialized rate limiting."""

    def __init__(
        self,
        *,
        min_interval: float = 1.2,
        timeout_seconds: float = 10.0,
        session: Optional[requests.Session] = None,
        jitter_range: tuple[float, float] = (0.1, 0.35),
    ) -> None:
        self.min_interval = max(0.0, float(min_interval))
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.jitter_range = jitter_range
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": UA})
        self._lock = RLock()
        self._last_call = 0.0

    def get(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> requests.Response:
        with self._lock:
            wait = self.min_interval - (time.time() - self._last_call)
            if wait > 0:
                low, high = self.jitter_range
                time.sleep(wait + random.uniform(low, high))
            try:
                return self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=timeout or self.timeout_seconds,
                )
            finally:
                self._last_call = time.time()


class AShareDirectAdapter:
    """A-share direct data adapter using first-phase a-stock-data endpoints."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        eastmoney_min_interval: float = 1.2,
        timeout_seconds: float = 10.0,
        reports_max_pages: int = 1,
        client: Optional[EastMoneyClient] = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.reports_max_pages = max(1, int(reports_max_pages))
        self.client = client or EastMoneyClient(
            min_interval=eastmoney_min_interval,
            timeout_seconds=timeout_seconds,
        )

    def _not_supported(self, stock_code: str, reason: str = "not supported") -> Dict[str, Any]:
        return {
            "status": "not_supported",
            "data": {},
            "source_chain": [{"provider": "ashare_direct", "result": "not_supported", "duration_ms": 0}],
            "errors": [reason],
            "stock_code": stock_code,
        }

    def _disabled(self, stock_code: str) -> Dict[str, Any]:
        return self._not_supported(stock_code, "ashare direct adapter disabled")

    def _guard(self, stock_code: Any) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
        code = normalize_a_share_code(stock_code)
        if not self.enabled:
            return code, self._disabled(code)
        if not is_a_share_stock(code):
            return code, self._not_supported(code, "only A-share individual stocks are supported")
        return code, None

    def _datacenter(
        self,
        report_name: str,
        *,
        filter_str: str = "",
        page_size: int = 50,
        sort_columns: str = "",
        sort_types: str = "-1",
    ) -> List[Dict[str, Any]]:
        params = {
            "reportName": report_name,
            "columns": "ALL",
            "filter": filter_str,
            "pageNumber": "1",
            "pageSize": str(page_size),
            "sortColumns": sort_columns,
            "sortTypes": sort_types,
            "source": "WEB",
            "client": "WEB",
        }
        response = self.client.get(DATACENTER_URL, params=params, timeout=self.timeout_seconds)
        response.raise_for_status()
        payload = response.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        data = result.get("data") if isinstance(result, dict) else None
        return data if isinstance(data, list) else []

    def get_research_reports(self, stock_code: Any, max_pages: Optional[int] = None) -> Dict[str, Any]:
        """Return compact EastMoney research report records."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        pages = max(1, int(max_pages or self.reports_max_pages))
        records: List[Dict[str, Any]] = []
        errors: List[str] = []
        try:
            for page in range(1, pages + 1):
                params = {
                    "industryCode": "*",
                    "pageSize": "50",
                    "industry": "*",
                    "rating": "*",
                    "ratingChange": "*",
                    "beginTime": "2000-01-01",
                    "endTime": "2030-01-01",
                    "pageNo": str(page),
                    "fields": "",
                    "qType": "0",
                    "orgCode": "",
                    "code": code,
                    "rcode": "",
                    "p": str(page),
                    "pageNum": str(page),
                    "pageNumber": str(page),
                }
                response = self.client.get(
                    REPORT_API,
                    params=params,
                    headers={"Referer": "https://data.eastmoney.com/"},
                    timeout=max(self.timeout_seconds, 15),
                )
                response.raise_for_status()
                payload = response.json()
                rows = payload.get("data") if isinstance(payload, dict) else None
                if not rows:
                    break
                for row in rows:
                    records.append({
                        "title": row.get("title", ""),
                        "publish_date": str(row.get("publishDate", ""))[:10],
                        "organization": row.get("orgSName", ""),
                        "rating": row.get("emRatingName", ""),
                        "industry": row.get("indvInduName", ""),
                        "info_code": row.get("infoCode", ""),
                        "predict_this_year_eps": _safe_float(row.get("predictThisYearEps")),
                        "predict_next_year_eps": _safe_float(row.get("predictNextYearEps")),
                        "predict_next_two_year_eps": _safe_float(row.get("predictNextTwoYearEps")),
                    })
                total_pages = _safe_int(payload.get("TotalPage")) or page
                if page >= total_pages:
                    break
        except Exception as exc:
            logger.debug("A-share reports failed for %s: %s", code, exc)
            errors.append(f"eastmoney_reports:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if records else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"reports": records[: min(len(records), 20)]},
            "source_chain": [{"provider": "ashare_direct.eastmoney_reports", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_tencent_quote(self, stock_code: Any) -> Dict[str, Any]:
        """Return Tencent quote valuation fields: PE/PB/market cap/turnover/limits."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        data: Dict[str, Any] = {}
        try:
            prefix = "sh" if code.startswith(("6", "9")) else ("bj" if code.startswith("8") else "sz")
            req = urllib.request.Request("https://qt.gtimg.cn/q=" + prefix + code)
            req.add_header("User-Agent", "Mozilla/5.0")
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("gbk", errors="ignore")
            vals = raw.split('"')[1].split("~") if '"' in raw else []
            if len(vals) >= 53:
                data = {
                    "name": vals[1],
                    "price": _safe_float(vals[3]),
                    "last_close": _safe_float(vals[4]),
                    "open": _safe_float(vals[5]),
                    "change_amt": _safe_float(vals[31]),
                    "change_pct": _safe_float(vals[32]),
                    "high": _safe_float(vals[33]),
                    "low": _safe_float(vals[34]),
                    "amount_wan": _safe_float(vals[37]),
                    "turnover_pct": _safe_float(vals[38]),
                    "pe_ttm": _safe_float(vals[39]),
                    "amplitude_pct": _safe_float(vals[43]),
                    "total_mv_yi": _safe_float(vals[44]),
                    "float_mv_yi": _safe_float(vals[45]),
                    "pb": _safe_float(vals[46]),
                    "limit_up": _safe_float(vals[47]),
                    "limit_down": _safe_float(vals[48]),
                    "vol_ratio": _safe_float(vals[49]),
                    "pe_static": _safe_float(vals[52]),
                }
        except Exception as exc:
            logger.debug("Tencent quote failed for %s: %s", code, exc)
            errors.append(f"tencent_quote:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if data else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": data,
            "source_chain": [{"provider": "ashare_direct.tencent_quote", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_stock_info(self, stock_code: Any) -> Dict[str, Any]:
        """Return EastMoney stock identity, industry, shares and market cap."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        data: Dict[str, Any] = {}
        try:
            market_code = 1 if code.startswith("6") else 0
            response = self.client.get(
                "https://push2.eastmoney.com/api/qt/stock/get",
                params={
                    "fltt": "2",
                    "invt": "2",
                    "fields": "f57,f58,f84,f85,f127,f116,f117,f189,f43",
                    "secid": f"{market_code}.{code}",
                },
                headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            d = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(d, dict) and d:
                data = {
                    "code": d.get("f57", ""),
                    "name": d.get("f58", ""),
                    "industry": d.get("f127", ""),
                    "total_shares": _safe_float(d.get("f84")),
                    "float_shares": _safe_float(d.get("f85")),
                    "total_mv": _safe_float(d.get("f116")),
                    "float_mv": _safe_float(d.get("f117")),
                    "list_date": str(d.get("f189", "")),
                    "price": _safe_float(d.get("f43")),
                }
        except Exception as exc:
            logger.debug("EastMoney stock info failed for %s: %s", code, exc)
            errors.append(f"eastmoney_stock_info:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if data else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": data,
            "source_chain": [{"provider": "ashare_direct.eastmoney_stock_info", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_baidu_kline_ma(self, stock_code: Any, start_time: str = "") -> Dict[str, Any]:
        """Return Baidu kline rows that include MA5/MA10/MA20 fields."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows: List[Dict[str, Any]] = []
        keys: List[str] = []
        try:
            response = requests.get(
                "https://finance.pae.baidu.com/selfselect/getstockquotation",
                params={
                    "all": "1",
                    "isIndex": "false",
                    "isBk": "false",
                    "isBlock": "false",
                    "isFutures": "false",
                    "isStock": "true",
                    "newFormat": "1",
                    "group": "quotation_kline_ab",
                    "finClientType": "pc",
                    "code": code,
                    "start_time": start_time,
                    "ktype": "1",
                },
                headers={
                    "User-Agent": UA,
                    "Accept": "application/vnd.finance-web.v1+json",
                    "Origin": "https://gushitong.baidu.com",
                    "Referer": "https://gushitong.baidu.com/",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            md = ((payload.get("Result") or {}).get("newMarketData") or {}) if isinstance(payload, dict) else {}
            keys = list(md.get("keys") or [])
            for line in str(md.get("marketData") or "").split(";"):
                parts = line.split(",")
                if len(parts) >= len(keys) and keys:
                    item = {key: parts[idx] for idx, key in enumerate(keys)}
                    rows.append(item)
        except Exception as exc:
            logger.debug("Baidu kline MA failed for %s: %s", code, exc)
            errors.append(f"baidu_kline_with_ma:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"keys": keys, "rows": rows[-20:]},
            "source_chain": [{"provider": "ashare_direct.baidu_kline_with_ma", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_industry_reports(
        self,
        industry_code: str = "*",
        max_pages: int = 1,
        begin: str = "2024-01-01",
    ) -> Dict[str, Any]:
        """Return EastMoney industry research reports."""
        start = time.time()
        errors: List[str] = []
        records: List[Dict[str, Any]] = []
        try:
            pages = max(1, int(max_pages))
            for page in range(1, pages + 1):
                response = self.client.get(
                    REPORT_API,
                    params={
                        "industryCode": industry_code or "*",
                        "pageSize": "50",
                        "industry": "*",
                        "rating": "*",
                        "ratingChange": "*",
                        "beginTime": begin,
                        "endTime": "2030-01-01",
                        "pageNo": str(page),
                        "fields": "",
                        "qType": "1",
                    },
                    headers={"Referer": "https://data.eastmoney.com/"},
                    timeout=max(self.timeout_seconds, 15),
                )
                response.raise_for_status()
                payload = response.json()
                rows = payload.get("data") if isinstance(payload, dict) else None
                if not rows:
                    break
                for row in rows:
                    records.append({
                        "title": row.get("title", ""),
                        "publish_date": str(row.get("publishDate", ""))[:10],
                        "organization": row.get("orgSName", ""),
                        "rating": row.get("emRatingName", ""),
                        "industry_name": row.get("industryName", ""),
                        "industry_code": row.get("industryCode", ""),
                        "report_type": row.get("reportType", ""),
                        "pages": _safe_int(row.get("attachPages")),
                        "size_kb": _safe_float(row.get("attachSize")),
                        "info_code": row.get("infoCode", ""),
                    })
                total_pages = _safe_int(payload.get("TotalPage")) or page
                if page >= total_pages:
                    break
        except Exception as exc:
            logger.debug("EastMoney industry reports failed for %s: %s", industry_code, exc)
            errors.append(f"eastmoney_industry_reports:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if records else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"reports": records[:20]},
            "source_chain": [{"provider": "ashare_direct.eastmoney_industry_reports", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def download_report_pdf(self, info_code: str, title: str = "", target_dir: str = "reports") -> Dict[str, Any]:
        """Download an EastMoney report PDF by infoCode."""
        start = time.time()
        errors: List[str] = []
        data: Dict[str, Any] = {}
        try:
            clean_title = re.sub(r'[\\/:*?"<>|]', "_", title or info_code)[:80]
            target = Path(target_dir) / f"{info_code}_{clean_title}.pdf"
            if not target.exists():
                response = self.client.get(
                    REPORT_PDF_TEMPLATE.format(info_code=info_code),
                    headers={"Referer": "https://data.eastmoney.com/"},
                    timeout=max(self.timeout_seconds, 30),
                )
                response.raise_for_status()
                if len(response.content) < 1024:
                    raise RuntimeError("PDF content too small")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(response.content)
            data = {"path": str(target), "bytes": target.stat().st_size}
        except Exception as exc:
            logger.debug("EastMoney PDF download failed for %s: %s", info_code, exc)
            errors.append(f"download_pdf:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if data else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": data,
            "source_chain": [{"provider": "ashare_direct.download_pdf", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def get_eps_forecast(self, stock_code: Any) -> Dict[str, Any]:
        """Return THS consensus EPS forecast and derived valuation inputs."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        data: Dict[str, Any] = {}
        try:
            response = requests.get(
                f"https://basic.10jqka.com.cn/new/{code}/worth.html",
                headers={"User-Agent": UA, "Referer": "https://basic.10jqka.com.cn/"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            response.encoding = "gbk"
            tables = pd.read_html(StringIO(response.text))
            target = None
            for df in tables:
                cols = [str(c) for c in df.columns]
                text = " ".join(cols) + " " + " ".join(str(v) for v in df.head(3).to_numpy().flat)
                if "每股收益" in text or "预测机构数" in text or "均值" in text:
                    target = df
                    break
            if target is not None and not target.empty:
                rows = []
                for _, row in target.iterrows():
                    year = str(row.iloc[0]) if len(row) > 0 else ""
                    analyst_count = _safe_int(_first_present(row, ["预测机构数", "机构数"]) or (row.iloc[1] if len(row) > 1 else None))
                    mean_eps = _safe_float(_first_present(row, ["均值", "平均"]) or (row.iloc[2] if len(row) > 2 else None))
                    if mean_eps is not None:
                        rows.append({"year": year, "eps": mean_eps, "analyst_count": analyst_count})
                if rows:
                    data = {
                        "forecast_eps_current_year": rows[0].get("eps"),
                        "forecast_eps_next_year": rows[1].get("eps") if len(rows) > 1 else None,
                        "forecast_analyst_count": rows[0].get("analyst_count"),
                        "forecast_rows": rows[:3],
                    }
        except Exception as exc:
            logger.debug("A-share EPS forecast failed for %s: %s", code, exc)
            errors.append(f"ths_eps_forecast:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if data else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": data,
            "source_chain": [{"provider": "ashare_direct.ths_eps_forecast", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_concept_blocks(self, stock_code: Any) -> Dict[str, Any]:
        """Return EastMoney slist belong-board results for an A-share stock."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        boards: List[Dict[str, Any]] = []
        try:
            market_code = 1 if code.startswith("6") else 0
            params = {
                "fltt": "2",
                "invt": "2",
                "secid": f"{market_code}.{code}",
                "spt": "3",
                "pi": "0",
                "pz": "200",
                "po": "1",
                "fields": "f12,f14,f3,f128",
            }
            response = self.client.get(
                "https://push2.eastmoney.com/api/qt/slist/get",
                params=params,
                headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            diff = ((payload.get("data") or {}).get("diff") or {}) if isinstance(payload, dict) else {}
            items = diff.values() if isinstance(diff, dict) else diff
            seen = set()
            for item in items or []:
                name = str(item.get("f14", "")).strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                boards.append({
                    "name": name,
                    "code": item.get("f12", ""),
                    "change_pct": _safe_float(item.get("f3")),
                    "lead_stock": item.get("f128", ""),
                    "source": "eastmoney_slist",
                })
        except Exception as exc:
            logger.debug("A-share concept blocks failed for %s: %s", code, exc)
            errors.append(f"eastmoney_concept_blocks:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if boards else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"boards": boards, "concept_tags": [item["name"] for item in boards]},
            "source_chain": [{"provider": "ashare_direct.eastmoney_concept_blocks", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_fund_flow_120d(self, stock_code: Any) -> Dict[str, Any]:
        """Return 120-day EastMoney main-force fund-flow summary."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows: List[Dict[str, Any]] = []
        try:
            market_code = 1 if code.startswith("6") else 0
            params = {
                "secid": f"{market_code}.{code}",
                "fields1": "f1,f2,f3,f7",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
                "lmt": "120",
            }
            response = self.client.get(
                "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
                params=params,
                headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
                timeout=max(self.timeout_seconds, 15),
            )
            response.raise_for_status()
            payload = response.json()
            for line in ((payload.get("data") or {}).get("klines") or []):
                parts = str(line).split(",")
                if len(parts) >= 6:
                    rows.append({
                        "date": parts[0],
                        "main_net": _safe_float(parts[1]) or 0.0,
                        "small_net": _safe_float(parts[2]) or 0.0,
                        "mid_net": _safe_float(parts[3]) or 0.0,
                        "large_net": _safe_float(parts[4]) or 0.0,
                        "super_net": _safe_float(parts[5]) or 0.0,
                    })
        except Exception as exc:
            logger.debug("A-share 120d fund flow failed for %s: %s", code, exc)
            errors.append(f"stock_fund_flow_120d:{type(exc).__name__}")
        recent_20 = rows[-20:]
        summary = {
            "latest": rows[-1] if rows else {},
            "recent_20_main_net": round(sum(item["main_net"] for item in recent_20), 2) if recent_20 else None,
            "recent_20_super_net": round(sum(item["super_net"] for item in recent_20), 2) if recent_20 else None,
            "sample": rows[-5:],
        }
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": summary,
            "source_chain": [{"provider": "ashare_direct.stock_fund_flow_120d", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_dragon_tiger_detail(self, stock_code: Any, trade_date: Optional[str] = None, look_back: int = 30) -> Dict[str, Any]:
        """Return EastMoney dragon-tiger records and seat details."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        trade_date = trade_date or datetime.now().strftime("%Y-%m-%d")
        start = time.time()
        errors: List[str] = []
        records: List[Dict[str, Any]] = []
        seats = {"buy": [], "sell": []}
        institution = {"buy_amt_wan": 0.0, "sell_amt_wan": 0.0, "net_amt_wan": 0.0}
        try:
            begin = (datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=max(1, look_back))).strftime("%Y-%m-%d")
            rows = self._datacenter(
                "RPT_DAILYBILLBOARD_DETAILSNEW",
                filter_str=f"(TRADE_DATE>='{begin}')(TRADE_DATE<='{trade_date}')(SECURITY_CODE=\"{code}\")",
                page_size=50,
                sort_columns="TRADE_DATE",
                sort_types="-1",
            )
            for row in rows:
                records.append({
                    "date": str(row.get("TRADE_DATE", ""))[:10],
                    "reason": row.get("EXPLANATION", ""),
                    "net_buy_wan": round(float(row.get("BILLBOARD_NET_AMT") or 0) / 10000, 2),
                    "turnover_pct": _safe_float(row.get("TURNOVERRATE")),
                })
            if records:
                latest_date = records[0]["date"]
                for report_name, side, sort_column in (
                    ("RPT_BILLBOARD_DAILYDETAILSBUY", "buy", "BUY"),
                    ("RPT_BILLBOARD_DAILYDETAILSSELL", "sell", "SELL"),
                ):
                    details = self._datacenter(
                        report_name,
                        filter_str=f"(TRADE_DATE='{latest_date}')(SECURITY_CODE=\"{code}\")",
                        page_size=10,
                        sort_columns=sort_column,
                        sort_types="-1",
                    )
                    for row in details[:5]:
                        buy_amt = float(row.get("BUY") or 0) / 10000
                        sell_amt = float(row.get("SELL") or 0) / 10000
                        seats[side].append({
                            "name": row.get("OPERATEDEPT_NAME", ""),
                            "buy_amt_wan": round(buy_amt, 2),
                            "sell_amt_wan": round(sell_amt, 2),
                            "net_amt_wan": round(float(row.get("NET") or 0) / 10000, 2),
                        })
                        if str(row.get("OPERATEDEPT_CODE", "")) == "0":
                            institution["buy_amt_wan"] += buy_amt
                            institution["sell_amt_wan"] += sell_amt
                institution["buy_amt_wan"] = round(institution["buy_amt_wan"], 2)
                institution["sell_amt_wan"] = round(institution["sell_amt_wan"], 2)
                institution["net_amt_wan"] = round(institution["buy_amt_wan"] - institution["sell_amt_wan"], 2)
        except Exception as exc:
            logger.debug("A-share dragon tiger detail failed for %s: %s", code, exc)
            errors.append(f"dragon_tiger_board:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if records else ("partial" if errors else "ok")
        return {
            "status": status,
            "data": {
                "is_on_list": bool(records),
                "recent_count": len(records),
                "latest_date": records[0]["date"] if records else None,
                "records": records[:10],
                "buy_seats": seats["buy"],
                "sell_seats": seats["sell"],
                "institution_net_buy_wan": institution["net_amt_wan"],
                "institution": institution,
            },
            "source_chain": [{"provider": "ashare_direct.dragon_tiger_board", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_lockup_expiry(self, stock_code: Any, trade_date: Optional[str] = None, forward_days: int = 90) -> Dict[str, Any]:
        """Return upcoming and recent lockup expiry records."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        trade_date = trade_date or datetime.now().strftime("%Y-%m-%d")
        start = time.time()
        errors: List[str] = []
        history: List[Dict[str, Any]] = []
        upcoming: List[Dict[str, Any]] = []
        try:
            history_rows = self._datacenter(
                "RPT_LIFT_STAGE",
                filter_str=f"(SECURITY_CODE=\"{code}\")",
                page_size=10,
                sort_columns="FREE_DATE",
                sort_types="-1",
            )
            for row in history_rows:
                history.append({
                    "date": str(row.get("FREE_DATE", ""))[:10],
                    "type": row.get("LIMITED_STOCK_TYPE", ""),
                    "shares": row.get("FREE_SHARES_NUM", 0),
                    "ratio": row.get("FREE_RATIO", 0),
                })
            end = (datetime.strptime(trade_date, "%Y-%m-%d") + timedelta(days=max(1, forward_days))).strftime("%Y-%m-%d")
            upcoming_rows = self._datacenter(
                "RPT_LIFT_STAGE",
                filter_str=f"(SECURITY_CODE=\"{code}\")(FREE_DATE>='{trade_date}')(FREE_DATE<='{end}')",
                page_size=20,
                sort_columns="FREE_DATE",
                sort_types="1",
            )
            for row in upcoming_rows:
                upcoming.append({
                    "date": str(row.get("FREE_DATE", ""))[:10],
                    "type": row.get("LIMITED_STOCK_TYPE", ""),
                    "shares": row.get("FREE_SHARES_NUM", 0),
                    "ratio": row.get("FREE_RATIO", 0),
                })
        except Exception as exc:
            logger.debug("A-share lockup expiry failed for %s: %s", code, exc)
            errors.append(f"lockup_expiry:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if history or upcoming else ("partial" if errors else "ok")
        return {
            "status": status,
            "data": {"history": history[:5], "upcoming": upcoming},
            "source_chain": [{"provider": "ashare_direct.lockup_expiry", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_holder_changes(self, stock_code: Any, page_size: int = 10) -> Dict[str, Any]:
        """Return shareholder-count changes from EastMoney datacenter."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            rows = self._datacenter(
                "RPT_HOLDERNUMLATEST",
                filter_str=f"(SECURITY_CODE=\"{code}\")",
                page_size=page_size,
                sort_columns="END_DATE",
                sort_types="-1",
            )
            for row in rows:
                rows_out.append({
                    "date": str(row.get("END_DATE", ""))[:10],
                    "holder_num": row.get("HOLDER_NUM", 0),
                    "change_num": row.get("HOLDER_NUM_CHANGE", 0),
                    "change_ratio": row.get("HOLDER_NUM_RATIO", 0),
                    "avg_shares": row.get("AVG_FREE_SHARES", 0),
                })
        except Exception as exc:
            logger.debug("A-share holder changes failed for %s: %s", code, exc)
            errors.append(f"holder_num_change:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"holder_changes": rows_out},
            "source_chain": [{"provider": "ashare_direct.holder_num_change", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_margin_trading(self, stock_code: Any, page_size: int = 30) -> Dict[str, Any]:
        """Return daily margin trading records."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            rows = self._datacenter(
                "RPTA_WEB_RZRQ_GGMX",
                filter_str=f'(SCODE="{code}")',
                page_size=page_size,
                sort_columns="DATE",
                sort_types="-1",
            )
            for row in rows:
                rows_out.append({
                    "date": str(row.get("DATE", ""))[:10],
                    "financing_balance": row.get("RZYE", 0),
                    "financing_buy": row.get("RZMRE", 0),
                    "financing_repay": row.get("RZCHE", 0),
                    "short_balance": row.get("RQYE", 0),
                    "short_sell_volume": row.get("RQMCL", 0),
                    "short_repay_volume": row.get("RQCHL", 0),
                    "margin_balance": row.get("RZRQYE", 0),
                })
        except Exception as exc:
            logger.debug("A-share margin trading failed for %s: %s", code, exc)
            errors.append(f"margin_trading:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"records": rows_out},
            "source_chain": [{"provider": "ashare_direct.margin_trading", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_block_trades(self, stock_code: Any, page_size: int = 20) -> Dict[str, Any]:
        """Return block trade records."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            rows = self._datacenter(
                "RPT_DATA_BLOCKTRADE",
                filter_str=f'(SECURITY_CODE="{code}")',
                page_size=page_size,
                sort_columns="TRADE_DATE",
                sort_types="-1",
            )
            for row in rows:
                close = _safe_float(row.get("CLOSE_PRICE")) or 0
                deal_price = _safe_float(row.get("DEAL_PRICE")) or 0
                premium = ((deal_price / close - 1) * 100) if close else None
                rows_out.append({
                    "date": str(row.get("TRADE_DATE", ""))[:10],
                    "price": deal_price,
                    "close": close,
                    "premium_pct": round(premium, 2) if premium is not None else None,
                    "volume": row.get("DEAL_VOLUME", 0),
                    "amount": row.get("DEAL_AMT", 0),
                    "buyer": row.get("BUYER_NAME", ""),
                    "seller": row.get("SELLER_NAME", ""),
                })
        except Exception as exc:
            logger.debug("A-share block trades failed for %s: %s", code, exc)
            errors.append(f"block_trade:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"records": rows_out},
            "source_chain": [{"provider": "ashare_direct.block_trade", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_dividend_history(self, stock_code: Any, page_size: int = 20) -> Dict[str, Any]:
        """Return dividend and bonus-share history."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            rows = self._datacenter(
                "RPT_SHAREBONUS_DET",
                filter_str=f'(SECURITY_CODE="{code}")',
                page_size=page_size,
                sort_columns="EX_DIVIDEND_DATE",
                sort_types="-1",
            )
            for row in rows:
                rows_out.append({
                    "date": str(row.get("EX_DIVIDEND_DATE", ""))[:10],
                    "bonus_rmb": row.get("PRETAX_BONUS_RMB", 0),
                    "transfer_ratio": row.get("TRANSFER_RATIO", 0),
                    "bonus_ratio": row.get("BONUS_RATIO", 0),
                    "plan": row.get("ASSIGN_PROGRESS", ""),
                })
        except Exception as exc:
            logger.debug("A-share dividend history failed for %s: %s", code, exc)
            errors.append(f"dividend_history:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"records": rows_out},
            "source_chain": [{"provider": "ashare_direct.dividend_history", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_fund_flow_minute(self, stock_code: Any) -> Dict[str, Any]:
        """Return intraday minute-level fund flow rows."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            market_code = 1 if code.startswith("6") else 0
            response = self.client.get(
                "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get",
                params={
                    "secid": f"{market_code}.{code}",
                    "klt": 1,
                    "fields1": "f1,f2,f3,f7",
                    "fields2": "f51,f52,f53,f54,f55,f56,f57",
                },
                headers={
                    "User-Agent": UA,
                    "Referer": "https://quote.eastmoney.com/",
                    "Origin": "https://quote.eastmoney.com",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            for line in ((payload.get("data") or {}).get("klines") or []):
                parts = str(line).split(",")
                if len(parts) >= 6:
                    rows_out.append({
                        "time": parts[0],
                        "main_net": _safe_float(parts[1]) or 0.0,
                        "small_net": _safe_float(parts[2]) or 0.0,
                        "mid_net": _safe_float(parts[3]) or 0.0,
                        "large_net": _safe_float(parts[4]) or 0.0,
                        "super_net": _safe_float(parts[5]) or 0.0,
                    })
        except Exception as exc:
            logger.debug("A-share minute fund flow failed for %s: %s", code, exc)
            errors.append(f"eastmoney_fund_flow_minute:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        recent = rows_out[-30:]
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {
                "latest": rows_out[-1] if rows_out else {},
                "total_main_net": round(sum(item["main_net"] for item in rows_out), 2) if rows_out else None,
                "sample": recent,
            },
            "source_chain": [{"provider": "ashare_direct.eastmoney_fund_flow_minute", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_stock_news(self, stock_code: Any, page_size: int = 20) -> Dict[str, Any]:
        """Return EastMoney stock-specific news."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            callback = "jQuery_news"
            inner_params = json.dumps(
                {
                    "uid": "",
                    "keyword": code,
                    "type": ["cmsArticleWebOld"],
                    "client": "web",
                    "clientType": "web",
                    "clientVersion": "curr",
                    "param": {
                        "cmsArticleWebOld": {
                            "searchScope": "default",
                            "sort": "default",
                            "pageIndex": 1,
                            "pageSize": page_size,
                            "preTag": "",
                            "postTag": "",
                        }
                    },
                },
                separators=(",", ":"),
            )
            response = self.client.get(
                "https://search-api-web.eastmoney.com/search/jsonp",
                params={"cb": callback, "param": inner_params},
                headers={"User-Agent": UA, "Referer": "https://so.eastmoney.com/"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            text = response.text
            payload = json.loads(text[text.index("(") + 1 : text.rindex(")")])
            articles = (payload.get("result") or {}).get("cmsArticleWebOld") or []
            for item in articles:
                rows_out.append({
                    "title": _strip_html(item.get("title", "")),
                    "summary": _strip_html(item.get("content", ""))[:200],
                    "time": item.get("date", ""),
                    "source": item.get("mediaName", ""),
                    "url": item.get("url", ""),
                })
        except Exception as exc:
            logger.debug("A-share stock news failed for %s: %s", code, exc)
            errors.append(f"eastmoney_stock_news:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"news": rows_out},
            "source_chain": [{"provider": "ashare_direct.eastmoney_stock_news", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_global_news(self, page_size: int = 50) -> Dict[str, Any]:
        """Return EastMoney 7x24 global financial news."""
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            response = self.client.get(
                "https://np-weblist.eastmoney.com/comm/web/getFastNewsList",
                params={
                    "client": "web",
                    "biz": "web_724",
                    "fastColumn": "102",
                    "sortEnd": "",
                    "pageSize": str(page_size),
                    "req_trace": str(uuid.uuid4()),
                },
                headers={"User-Agent": UA, "Referer": "https://kuaixun.eastmoney.com/"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            for item in ((payload.get("data") or {}).get("fastNewsList") or []):
                rows_out.append({
                    "title": item.get("title", ""),
                    "summary": str(item.get("summary", ""))[:200],
                    "time": item.get("showTime", ""),
                })
        except Exception as exc:
            logger.debug("EastMoney global news failed: %s", exc)
            errors.append(f"eastmoney_global_news:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"news": rows_out},
            "source_chain": [{"provider": "ashare_direct.eastmoney_global_news", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def get_sina_financial_report(self, stock_code: Any, report_type: str = "lrb", num: int = 8) -> Dict[str, Any]:
        """Return Sina balance sheet / income statement / cashflow rows."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        safe_type = report_type if report_type in {"fzb", "lrb", "llb"} else "lrb"
        try:
            prefix = "sh" if code.startswith("6") else "sz"
            response = requests.get(
                "https://quotes.sina.cn/cn/api/openapi.php/CompanyFinanceService.getFinanceReport2022",
                params={
                    "paperCode": f"{prefix}{code}",
                    "source": safe_type,
                    "type": "0",
                    "page": "1",
                    "num": str(max(1, int(num))),
                },
                headers={"User-Agent": UA},
                timeout=max(self.timeout_seconds, 15),
            )
            response.raise_for_status()
            report_list = (((response.json().get("result") or {}).get("data") or {}).get("report_list") or {})
            for period in sorted(report_list.keys(), reverse=True)[: max(1, int(num))]:
                obj = report_list[period]
                rec: Dict[str, Any] = {"report_date": f"{period[:4]}-{period[4:6]}-{period[6:8]}"}
                for item in obj.get("data", []) or []:
                    title = item.get("item_title", "")
                    if title and item.get("item_value") is not None:
                        rec[title] = item.get("item_value")
                        if item.get("item_tongbi") not in (None, ""):
                            rec[title + "_yoy"] = item.get("item_tongbi")
                rows_out.append(rec)
        except Exception as exc:
            logger.debug("Sina financial report failed for %s: %s", code, exc)
            errors.append(f"sina_financial_report:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"report_type": safe_type, "records": rows_out},
            "source_chain": [{"provider": f"ashare_direct.sina_financial_report.{safe_type}", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def _cninfo_orgid(self, code: str) -> str:
        global _CNINFO_ORGID_MAP
        if not _CNINFO_ORGID_MAP:
            try:
                response = requests.get(
                    "http://www.cninfo.com.cn/new/data/szse_stock.json",
                    headers={"User-Agent": UA},
                    timeout=max(self.timeout_seconds, 15),
                )
                response.raise_for_status()
                _CNINFO_ORGID_MAP = {
                    item["code"]: item["orgId"]
                    for item in response.json().get("stockList", [])
                    if item.get("code") and item.get("orgId")
                }
            except Exception as exc:
                logger.debug("CNInfo orgId map failed: %s", exc)
        org = _CNINFO_ORGID_MAP.get(code)
        if org:
            return org
        if code.startswith("6"):
            return f"gssh0{code}"
        if code.startswith(("8", "4")):
            return f"gsbj0{code}"
        return f"gssz0{code}"

    def get_announcements(self, stock_code: Any, page_size: int = 30) -> Dict[str, Any]:
        """Return CNInfo announcements with dynamic orgId lookup."""
        code, blocked = self._guard(stock_code)
        if blocked:
            return blocked
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            org_id = self._cninfo_orgid(code)
            response = requests.post(
                "https://www.cninfo.com.cn/new/hisAnnouncement/query",
                data={
                    "stock": f"{code},{org_id}",
                    "tabName": "fulltext",
                    "pageSize": str(page_size),
                    "pageNum": "1",
                    "column": "",
                    "category": "",
                    "plate": "",
                    "seDate": "",
                    "searchkey": "",
                    "secid": "",
                    "sortName": "",
                    "sortType": "",
                    "isHLtitle": "true",
                },
                headers={
                    "User-Agent": UA,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Referer": "https://www.cninfo.com.cn/new/disclosure",
                    "Origin": "https://www.cninfo.com.cn",
                },
                timeout=max(self.timeout_seconds, 15),
            )
            response.raise_for_status()
            payload = response.json()
            for item in payload.get("announcements", []) or []:
                ts = item.get("announcementTime")
                if isinstance(ts, (int, float)):
                    date_text = datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d")
                else:
                    date_text = str(ts or "")[:10]
                rows_out.append({
                    "title": _strip_html(item.get("announcementTitle", "")),
                    "type": item.get("announcementTypeName", ""),
                    "date": date_text,
                    "url": f"https://www.cninfo.com.cn/new/disclosure/detail?annoId={item.get('announcementId', '')}",
                })
        except Exception as exc:
            logger.debug("CNInfo announcements failed for %s: %s", code, exc)
            errors.append(f"cninfo_announcements:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"announcements": rows_out},
            "source_chain": [{"provider": "ashare_direct.cninfo_announcements", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": code,
        }

    def get_hot_reasons(self, date: Optional[str] = None) -> Dict[str, Any]:
        """Return THS hot stocks with editorial reason tags."""
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            query_date = date or datetime.now().strftime("%Y-%m-%d")
            response = requests.get(
                f"http://zx.10jqka.com.cn/event/api/getharden/date/{query_date}/orderby/date/orderway/desc/charset/GBK/",
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "Chrome/117.0.0.0 Safari/537.36"
                    )
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errocode", 0) != 0:
                raise RuntimeError(str(payload.get("errormsg", "")))
            for item in payload.get("data") or []:
                rows_out.append({
                    "code": item.get("code", ""),
                    "name": item.get("name", ""),
                    "reason": item.get("reason", ""),
                    "close": _safe_float(item.get("close")),
                    "change_pct": _safe_float(item.get("zhangfu")),
                    "turnover_pct": _safe_float(item.get("huanshou")),
                    "amount": _safe_float(item.get("chengjiaoe")),
                    "big_order_net": _safe_float(item.get("ddejingliang")),
                    "market": item.get("market", ""),
                })
        except Exception as exc:
            logger.debug("THS hot reasons failed: %s", exc)
            errors.append(f"ths_hot_reason:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"date": date or datetime.now().strftime("%Y-%m-%d"), "stocks": rows_out},
            "source_chain": [{"provider": "ashare_direct.ths_hot_reason", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def get_northbound_realtime(self) -> Dict[str, Any]:
        """Return THS northbound intraday minute flow."""
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            response = requests.get(
                "https://data.hexin.cn/market/hsgtApi/method/dayChart/",
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "Chrome/117.0.0.0 Safari/537.36"
                    ),
                    "Host": "data.hexin.cn",
                    "Referer": "https://data.hexin.cn/",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            times = payload.get("time") or []
            hgt = payload.get("hgt") or []
            sgt = payload.get("sgt") or []
            for idx, time_text in enumerate(times):
                rows_out.append({
                    "time": time_text,
                    "hgt_yi": _safe_float(hgt[idx]) if idx < len(hgt) else None,
                    "sgt_yi": _safe_float(sgt[idx]) if idx < len(sgt) else None,
                })
        except Exception as exc:
            logger.debug("Northbound realtime failed: %s", exc)
            errors.append(f"hsgt_realtime:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"latest": rows_out[-1] if rows_out else {}, "sample": rows_out[-20:]},
            "source_chain": [{"provider": "ashare_direct.hsgt_realtime", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def get_industry_comparison(self, top_n: int = 20) -> Dict[str, Any]:
        """Return EastMoney industry board ranking."""
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            response = self.client.get(
                "https://push2.eastmoney.com/api/qt/clist/get",
                params={
                    "pn": "1",
                    "pz": "100",
                    "po": "1",
                    "np": "1",
                    "fltt": "2",
                    "invt": "2",
                    "fs": "m:90+t:2",
                    "fields": "f2,f3,f4,f12,f13,f14,f104,f105,f128,f136,f140,f141,f207",
                },
                headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            diff = ((payload.get("data") or {}).get("diff") or []) if isinstance(payload, dict) else []
            items = diff.values() if isinstance(diff, dict) else diff
            for idx, item in enumerate(items or []):
                rows_out.append({
                    "rank": idx + 1,
                    "name": item.get("f14", ""),
                    "code": item.get("f12", ""),
                    "change_pct": _safe_float(item.get("f3")),
                    "up_count": _safe_int(item.get("f104")),
                    "down_count": _safe_int(item.get("f105")),
                    "leader": item.get("f140", ""),
                    "leader_change": _safe_float(item.get("f136")),
                })
        except Exception as exc:
            logger.debug("Industry comparison failed: %s", exc)
            errors.append(f"industry_comparison:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        n = max(1, int(top_n))
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"top": rows_out[:n], "bottom": rows_out[-n:], "total": len(rows_out)},
            "source_chain": [{"provider": "ashare_direct.industry_comparison", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def get_daily_dragon_tiger(self, trade_date: Optional[str] = None, min_net_buy: Optional[float] = None) -> Dict[str, Any]:
        """Return full-market daily dragon-tiger board records."""
        query_date = trade_date or datetime.now().strftime("%Y-%m-%d")
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        try:
            rows = self._datacenter(
                "RPT_DAILYBILLBOARD_DETAILSNEW",
                filter_str=f"(TRADE_DATE>='{query_date}')(TRADE_DATE<='{query_date}')",
                page_size=500,
                sort_columns="BILLBOARD_NET_AMT",
                sort_types="-1",
            )
            for row in rows:
                net_buy = float(row.get("BILLBOARD_NET_AMT") or 0) / 10000
                if min_net_buy is not None and net_buy < float(min_net_buy):
                    continue
                rows_out.append({
                    "code": row.get("SECURITY_CODE", ""),
                    "name": row.get("SECURITY_NAME_ABBR", ""),
                    "reason": row.get("EXPLANATION", ""),
                    "date": str(row.get("TRADE_DATE", ""))[:10],
                    "close": _safe_float(row.get("CLOSE_PRICE")),
                    "change_pct": _safe_float(row.get("CHANGE_RATE")),
                    "net_buy_wan": round(net_buy, 2),
                    "buy_wan": round(float(row.get("BILLBOARD_BUY_AMT") or 0) / 10000, 2),
                    "sell_wan": round(float(row.get("BILLBOARD_SELL_AMT") or 0) / 10000, 2),
                    "turnover_pct": _safe_float(row.get("TURNOVERRATE")),
                })
        except Exception as exc:
            logger.debug("Daily dragon tiger failed for %s: %s", query_date, exc)
            errors.append(f"daily_dragon_tiger:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"date": query_date, "total_records": len(rows_out), "stocks": rows_out},
            "source_chain": [{"provider": "ashare_direct.daily_dragon_tiger", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }

    def iwencai_search(self, query: str, channel: str = "report", size: int = 50) -> Dict[str, Any]:
        """Return iwencai semantic search results when API key is configured."""
        start = time.time()
        errors: List[str] = []
        rows_out: List[Dict[str, Any]] = []
        api_key = os.environ.get("IWENCAI_API_KEY", "")
        base_url = os.environ.get("IWENCAI_BASE_URL", "https://openapi.iwencai.com")
        if not api_key:
            return {
                "status": "not_supported",
                "data": {"results": []},
                "source_chain": [{"provider": "ashare_direct.iwencai_search", "result": "not_supported", "duration_ms": 0}],
                "errors": ["IWENCAI_API_KEY not configured"],
                "stock_code": "",
            }
        try:
            response = requests.post(
                f"{base_url}/v1/comprehensive/search",
                json={
                    "channels": [channel],
                    "app_id": "AIME_SKILL",
                    "query": query,
                    "size": max(1, int(size)),
                },
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "X-Claw-Call-Type": "normal",
                    "X-Claw-Skill-Id": "report-search",
                    "X-Claw-Skill-Version": "2.0.0",
                    "X-Claw-Plugin-Id": "none",
                    "X-Claw-Plugin-Version": "none",
                    "X-Claw-Trace-Id": uuid.uuid4().hex + uuid.uuid4().hex,
                },
                timeout=max(self.timeout_seconds, 30),
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("status_code", 0) != 0:
                raise RuntimeError(str(payload.get("status_msg", "")))
            seen: set[str] = set()
            for item in payload.get("data") or []:
                uid = item.get("uid") or f"{item.get('title', '')}|{item.get('publish_date', '')}"
                if uid in seen:
                    continue
                seen.add(uid)
                extra = item.get("extra") or {}
                if isinstance(extra, str):
                    try:
                        extra = json.loads(extra)
                    except Exception:
                        extra = {}
                rows_out.append({
                    "uid": uid,
                    "title": item.get("title", ""),
                    "publish_date": item.get("publish_date", ""),
                    "score": _safe_float(item.get("score")),
                    "organization": extra.get("organization", "") if isinstance(extra, dict) else "",
                    "url": item.get("url", ""),
                    "summary": str(item.get("summary", ""))[:300],
                })
        except Exception as exc:
            logger.debug("iwencai search failed: %s", exc)
            errors.append(f"iwencai_search:{type(exc).__name__}")
        duration_ms = int((time.time() - start) * 1000)
        status = "ok" if rows_out else ("partial" if errors else "not_supported")
        return {
            "status": status,
            "data": {"query": query, "channel": channel, "results": rows_out},
            "source_chain": [{"provider": "ashare_direct.iwencai_search", "result": status, "duration_ms": duration_ms}],
            "errors": errors,
            "stock_code": "",
        }
