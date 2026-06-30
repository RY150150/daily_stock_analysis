# -*- coding: utf-8 -*-
"""Contract tests for A-share direct Agent tools."""

import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
if "fake_useragent" not in sys.modules:
    sys.modules["fake_useragent"] = MagicMock()

from src.agent.tools.ashare_tools import (
    ALL_ASHARE_TOOLS,
    _handle_get_dragon_tiger_detail,
    _handle_get_margin_trading,
    _handle_get_research_reports,
)


class _DummyAdapter:
    def get_research_reports(self, stock_code, max_pages=1):
        if stock_code == "AAPL":
            return {"stock_code": stock_code, "status": "not_supported", "data": {}, "errors": ["only A-share"]}
        return {
            "stock_code": stock_code,
            "status": "ok",
            "data": {"reports": [{"title": f"report-{i}"} for i in range(12)]},
            "errors": [],
        }

    def get_dragon_tiger_detail(self, stock_code, trade_date=None):
        return {
            "stock_code": stock_code,
            "status": "ok",
            "data": {
                "records": [{"date": "2026-06-01"}],
                "buy_seats": [{"name": "机构专用"}],
                "sell_seats": [],
                "institution_net_buy_wan": 100,
            },
            "errors": [],
        }

    def get_margin_trading(self, stock_code):
        return {
            "stock_code": stock_code,
            "status": "ok",
            "data": {"records": [{"date": f"2026-06-{i:02d}"} for i in range(1, 13)]},
            "errors": [],
        }


class TestAShareAgentTools(unittest.TestCase):
    def test_tool_names_registered_in_export_list(self) -> None:
        names = {tool.name for tool in ALL_ASHARE_TOOLS}
        self.assertIn("get_research_reports", names)
        self.assertIn("get_valuation_forecast", names)
        self.assertIn("get_dragon_tiger_detail", names)
        self.assertIn("get_lockup_risk", names)
        self.assertIn("get_holder_changes", names)
        self.assertIn("get_theme_boards", names)
        self.assertIn("get_realtime_valuation", names)
        self.assertIn("get_stock_info_direct", names)
        self.assertIn("get_margin_trading", names)
        self.assertIn("get_block_trades", names)
        self.assertIn("get_dividend_history", names)
        self.assertIn("get_announcements", names)
        self.assertIn("get_stock_news", names)
        self.assertIn("get_financial_statement", names)
        self.assertIn("get_industry_reports", names)
        self.assertIn("get_hot_reasons", names)
        self.assertIn("get_northbound_realtime", names)
        self.assertIn("get_industry_comparison", names)
        self.assertIn("get_daily_dragon_tiger", names)
        self.assertIn("get_global_news", names)
        self.assertIn("iwencai_search", names)

    def test_research_reports_tool_compacts_and_serializes(self) -> None:
        with patch("src.agent.tools.ashare_tools._get_adapter", return_value=_DummyAdapter()):
            result = _handle_get_research_reports("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["data"]["reports"]), 10)
        json.dumps(result, ensure_ascii=False)

    def test_non_a_share_status_surfaces_to_agent(self) -> None:
        with patch("src.agent.tools.ashare_tools._get_adapter", return_value=_DummyAdapter()):
            result = _handle_get_research_reports("AAPL")
        self.assertEqual(result["status"], "not_supported")
        self.assertIn("only A-share", result["errors"][0])

    def test_dragon_tiger_detail_tool_shape(self) -> None:
        with patch("src.agent.tools.ashare_tools._get_adapter", return_value=_DummyAdapter()):
            result = _handle_get_dragon_tiger_detail("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["institution_net_buy_wan"], 100)
        self.assertEqual(result["data"]["buy_seats"][0]["name"], "机构专用")
        json.dumps(result, ensure_ascii=False)

    def test_new_list_tools_compact(self) -> None:
        with patch("src.agent.tools.ashare_tools._get_adapter", return_value=_DummyAdapter()):
            result = _handle_get_margin_trading("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["data"]["records"]), 10)
        json.dumps(result, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
