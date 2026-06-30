# -*- coding: utf-8 -*-
"""A-share direct data tools for Agent workflows."""

from __future__ import annotations

import logging
from typing import Any, Dict

from src.agent.tools.registry import ToolDefinition, ToolParameter

logger = logging.getLogger(__name__)


def _get_adapter():
    from data_provider import DataFetcherManager

    manager = DataFetcherManager()
    return manager._get_ashare_direct_adapter()


def _compact(payload: Dict[str, Any], *, key: str, limit: int = 10) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {"status": "failed", "error": "invalid adapter payload"}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    value = data.get(key)
    if isinstance(value, list):
        data = dict(data)
        data[key] = value[:limit]
    return {
        "stock_code": payload.get("stock_code"),
        "status": payload.get("status", "partial"),
        "data": data,
        "errors": payload.get("errors", []),
    }


def _compact_named(payload: Dict[str, Any], *, list_key: str | None = None, limit: int = 10) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {"status": "failed", "error": "invalid adapter payload"}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    if list_key and isinstance(data.get(list_key), list):
        data = dict(data)
        data[list_key] = data[list_key][:limit]
    return {
        "stock_code": payload.get("stock_code"),
        "status": payload.get("status", "partial"),
        "data": data,
        "errors": payload.get("errors", []),
    }


def _handle_get_research_reports(stock_code: str, max_pages: int = 1) -> dict:
    """Get compact EastMoney research reports for an A-share stock."""
    try:
        return _compact(_get_adapter().get_research_reports(stock_code, max_pages=max_pages), key="reports", limit=10)
    except Exception as exc:
        logger.warning("get_research_reports failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_research_reports_tool = ToolDefinition(
    name="get_research_reports",
    description=(
        "Get recent EastMoney research report summaries for an A-share stock, including "
        "title, organization, rating and EPS forecasts. Does not download PDFs."
    ),
    parameters=[
        ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'"),
        ToolParameter("max_pages", "integer", "Maximum EastMoney report pages to fetch (default: 1)", required=False, default=1),
    ],
    handler=_handle_get_research_reports,
    category="data",
)


def _handle_get_valuation_forecast(stock_code: str) -> dict:
    """Get THS consensus EPS forecast for valuation analysis."""
    try:
        return _compact(_get_adapter().get_eps_forecast(stock_code), key="forecast_rows", limit=3)
    except Exception as exc:
        logger.warning("get_valuation_forecast failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_valuation_forecast_tool = ToolDefinition(
    name="get_valuation_forecast",
    description="Get THS consensus EPS forecast for an A-share stock, useful for forward PE and PEG analysis.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_valuation_forecast,
    category="data",
)


def _handle_get_capital_flow_detail(stock_code: str) -> dict:
    """Get 120-day main-force fund flow summary."""
    try:
        return _compact(_get_adapter().get_fund_flow_120d(stock_code), key="sample", limit=5)
    except Exception as exc:
        logger.warning("get_capital_flow_detail failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_capital_flow_detail_tool = ToolDefinition(
    name="get_capital_flow_detail",
    description="Get 120-day A-share main-force, large-order and super-large-order fund flow summary.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_capital_flow_detail,
    category="data",
)


def _handle_get_dragon_tiger_detail(stock_code: str, trade_date: str = "") -> dict:
    """Get dragon-tiger board records and seat details."""
    try:
        return _compact(
            _get_adapter().get_dragon_tiger_detail(stock_code, trade_date=trade_date or None),
            key="records",
            limit=10,
        )
    except Exception as exc:
        logger.warning("get_dragon_tiger_detail failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_dragon_tiger_detail_tool = ToolDefinition(
    name="get_dragon_tiger_detail",
    description="Get A-share dragon-tiger board records, buy/sell seats and institution net-buy detail.",
    parameters=[
        ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'"),
        ToolParameter("trade_date", "string", "Optional query end date in YYYY-MM-DD format", required=False, default=""),
    ],
    handler=_handle_get_dragon_tiger_detail,
    category="data",
)


def _handle_get_lockup_risk(stock_code: str, forward_days: int = 90) -> dict:
    """Get upcoming lockup-expiry risk."""
    try:
        return _compact(_get_adapter().get_lockup_expiry(stock_code, forward_days=forward_days), key="upcoming", limit=20)
    except Exception as exc:
        logger.warning("get_lockup_risk failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_lockup_risk_tool = ToolDefinition(
    name="get_lockup_risk",
    description="Get upcoming 90-day A-share restricted-share lockup expiry risk.",
    parameters=[
        ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'"),
        ToolParameter("forward_days", "integer", "Forward window in days (default: 90)", required=False, default=90),
    ],
    handler=_handle_get_lockup_risk,
    category="data",
)


def _handle_get_holder_changes(stock_code: str) -> dict:
    """Get shareholder-count changes."""
    try:
        return _compact(_get_adapter().get_holder_changes(stock_code), key="holder_changes", limit=10)
    except Exception as exc:
        logger.warning("get_holder_changes failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_holder_changes_tool = ToolDefinition(
    name="get_holder_changes",
    description="Get A-share shareholder-count changes and average free shares, useful for chip concentration analysis.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_holder_changes,
    category="data",
)


def _handle_get_theme_boards(stock_code: str) -> dict:
    """Get EastMoney belong-board/theme membership."""
    try:
        return _compact(_get_adapter().get_concept_blocks(stock_code), key="boards", limit=20)
    except Exception as exc:
        logger.warning("get_theme_boards failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_theme_boards_tool = ToolDefinition(
    name="get_theme_boards",
    description="Get A-share industry/concept/region board memberships from EastMoney slist.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_theme_boards,
    category="data",
)


def _handle_get_realtime_valuation(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_tencent_quote(stock_code))
    except Exception as exc:
        logger.warning("get_realtime_valuation failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_realtime_valuation_tool = ToolDefinition(
    name="get_realtime_valuation",
    description="Get Tencent real-time A-share valuation fields including PE, PB, market cap, turnover and limit prices.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_realtime_valuation,
    category="data",
)


def _handle_get_stock_info_direct(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_stock_info(stock_code))
    except Exception as exc:
        logger.warning("get_stock_info_direct failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_stock_info_direct_tool = ToolDefinition(
    name="get_stock_info_direct",
    description="Get EastMoney A-share base info including industry, shares, market cap and listing date.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_stock_info_direct,
    category="data",
)


def _handle_get_margin_trading(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_margin_trading(stock_code), list_key="records", limit=10)
    except Exception as exc:
        logger.warning("get_margin_trading failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_margin_trading_tool = ToolDefinition(
    name="get_margin_trading",
    description="Get A-share margin trading records including financing balance, buy, repay and short balance.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_margin_trading,
    category="data",
)


def _handle_get_block_trades(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_block_trades(stock_code), list_key="records", limit=10)
    except Exception as exc:
        logger.warning("get_block_trades failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_block_trades_tool = ToolDefinition(
    name="get_block_trades",
    description="Get A-share block trade records including premium/discount and buyer/seller departments.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_block_trades,
    category="data",
)


def _handle_get_dividend_history(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_dividend_history(stock_code), list_key="records", limit=10)
    except Exception as exc:
        logger.warning("get_dividend_history failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_dividend_history_tool = ToolDefinition(
    name="get_dividend_history",
    description="Get A-share dividend and bonus-share history.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_dividend_history,
    category="data",
)


def _handle_get_announcements(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_announcements(stock_code), list_key="announcements", limit=10)
    except Exception as exc:
        logger.warning("get_announcements failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_announcements_tool = ToolDefinition(
    name="get_announcements",
    description="Get recent CNInfo announcements for an A-share stock using dynamic orgId lookup.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_announcements,
    category="data",
)


def _handle_get_stock_news(stock_code: str) -> dict:
    try:
        return _compact_named(_get_adapter().get_stock_news(stock_code), list_key="news", limit=10)
    except Exception as exc:
        logger.warning("get_stock_news failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_stock_news_tool = ToolDefinition(
    name="get_stock_news",
    description="Get recent EastMoney stock-specific news for an A-share stock.",
    parameters=[ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'")],
    handler=_handle_get_stock_news,
    category="data",
)


def _handle_get_financial_statement(stock_code: str, report_type: str = "lrb") -> dict:
    try:
        return _compact_named(_get_adapter().get_sina_financial_report(stock_code, report_type=report_type), list_key="records", limit=6)
    except Exception as exc:
        logger.warning("get_financial_statement failed for %s: %s", stock_code, exc)
        return {"stock_code": stock_code, "status": "error", "error": str(exc)}


get_financial_statement_tool = ToolDefinition(
    name="get_financial_statement",
    description="Get Sina A-share financial statements. report_type: lrb income, fzb balance sheet, llb cash flow.",
    parameters=[
        ToolParameter("stock_code", "string", "A-share stock code, e.g. '600519'"),
        ToolParameter("report_type", "string", "lrb, fzb, or llb", required=False, default="lrb"),
    ],
    handler=_handle_get_financial_statement,
    category="data",
)


def _handle_get_industry_reports(industry_code: str = "*", max_pages: int = 1) -> dict:
    try:
        return _compact_named(_get_adapter().get_industry_reports(industry_code=industry_code, max_pages=max_pages), list_key="reports", limit=10)
    except Exception as exc:
        logger.warning("get_industry_reports failed for %s: %s", industry_code, exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


get_industry_reports_tool = ToolDefinition(
    name="get_industry_reports",
    description="Get EastMoney industry research report summaries. Use industry_code='*' for all industries.",
    parameters=[
        ToolParameter("industry_code", "string", "EastMoney industry code or '*'", required=False, default="*"),
        ToolParameter("max_pages", "integer", "Maximum pages to fetch", required=False, default=1),
    ],
    handler=_handle_get_industry_reports,
    category="data",
)


def _handle_get_hot_reasons(date: str = "") -> dict:
    try:
        return _compact_named(_get_adapter().get_hot_reasons(date=date or None), list_key="stocks", limit=20)
    except Exception as exc:
        logger.warning("get_hot_reasons failed: %s", exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


get_hot_reasons_tool = ToolDefinition(
    name="get_hot_reasons",
    description="Get THS hot stocks and editorial reason tags for a trade date.",
    parameters=[ToolParameter("date", "string", "Optional YYYY-MM-DD date", required=False, default="")],
    handler=_handle_get_hot_reasons,
    category="data",
)


def _handle_get_northbound_realtime() -> dict:
    try:
        return _compact_named(_get_adapter().get_northbound_realtime(), list_key="sample", limit=20)
    except Exception as exc:
        logger.warning("get_northbound_realtime failed: %s", exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


get_northbound_realtime_tool = ToolDefinition(
    name="get_northbound_realtime",
    description="Get THS northbound intraday minute flow summary.",
    parameters=[],
    handler=_handle_get_northbound_realtime,
    category="data",
)


def _handle_get_industry_comparison(top_n: int = 10) -> dict:
    try:
        return _compact_named(_get_adapter().get_industry_comparison(top_n=top_n))
    except Exception as exc:
        logger.warning("get_industry_comparison failed: %s", exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


get_industry_comparison_tool = ToolDefinition(
    name="get_industry_comparison",
    description="Get EastMoney industry board ranking with top and bottom industries.",
    parameters=[ToolParameter("top_n", "integer", "Number of top/bottom industries", required=False, default=10)],
    handler=_handle_get_industry_comparison,
    category="data",
)


def _handle_get_daily_dragon_tiger(trade_date: str = "", min_net_buy: float | None = None) -> dict:
    try:
        return _compact_named(
            _get_adapter().get_daily_dragon_tiger(trade_date=trade_date or None, min_net_buy=min_net_buy),
            list_key="stocks",
            limit=20,
        )
    except Exception as exc:
        logger.warning("get_daily_dragon_tiger failed: %s", exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


get_daily_dragon_tiger_tool = ToolDefinition(
    name="get_daily_dragon_tiger",
    description="Get full-market daily dragon-tiger board records.",
    parameters=[
        ToolParameter("trade_date", "string", "Optional YYYY-MM-DD date", required=False, default=""),
        ToolParameter("min_net_buy", "number", "Optional minimum net buy amount in 10k RMB", required=False, default=None),
    ],
    handler=_handle_get_daily_dragon_tiger,
    category="data",
)


def _handle_get_global_news() -> dict:
    try:
        return _compact_named(_get_adapter().get_global_news(page_size=30), list_key="news", limit=15)
    except Exception as exc:
        logger.warning("get_global_news failed: %s", exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


get_global_news_tool = ToolDefinition(
    name="get_global_news",
    description="Get EastMoney 7x24 global financial news.",
    parameters=[],
    handler=_handle_get_global_news,
    category="data",
)


def _handle_iwencai_search(query: str, channel: str = "report", size: int = 20) -> dict:
    try:
        return _compact_named(_get_adapter().iwencai_search(query=query, channel=channel, size=size), list_key="results", limit=20)
    except Exception as exc:
        logger.warning("iwencai_search failed: %s", exc)
        return {"stock_code": "", "status": "error", "error": str(exc)}


iwencai_search_tool = ToolDefinition(
    name="iwencai_search",
    description="Search iwencai report/news/announcement channels when IWENCAI_API_KEY is configured.",
    parameters=[
        ToolParameter("query", "string", "Natural-language search query"),
        ToolParameter("channel", "string", "report, news, or announcement", required=False, default="report"),
        ToolParameter("size", "integer", "Maximum result size", required=False, default=20),
    ],
    handler=_handle_iwencai_search,
    category="search",
)


ALL_ASHARE_TOOLS = [
    get_research_reports_tool,
    get_valuation_forecast_tool,
    get_capital_flow_detail_tool,
    get_dragon_tiger_detail_tool,
    get_lockup_risk_tool,
    get_holder_changes_tool,
    get_theme_boards_tool,
    get_realtime_valuation_tool,
    get_stock_info_direct_tool,
    get_margin_trading_tool,
    get_block_trades_tool,
    get_dividend_history_tool,
    get_announcements_tool,
    get_stock_news_tool,
    get_financial_statement_tool,
    get_industry_reports_tool,
    get_hot_reasons_tool,
    get_northbound_realtime_tool,
    get_industry_comparison_tool,
    get_daily_dragon_tiger_tool,
    get_global_news_tool,
    iwencai_search_tool,
]
