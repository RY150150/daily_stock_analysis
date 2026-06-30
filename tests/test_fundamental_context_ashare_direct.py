# -*- coding: utf-8 -*-
"""Tests for merging A-share direct data into fundamental_context."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
if "fake_useragent" not in sys.modules:
    sys.modules["fake_useragent"] = MagicMock()

from data_provider.base import DataFetcherManager


class _DummyAShareAdapter:
    enabled = True

    def get_eps_forecast(self, _code):
        return {
            "status": "ok",
            "data": {
                "forecast_eps_current_year": 2.0,
                "forecast_eps_next_year": 3.0,
                "forecast_analyst_count": 8,
            },
            "source_chain": [{"provider": "ashare_direct.ths_eps_forecast", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }

    def get_research_reports(self, _code):
        return {
            "status": "ok",
            "data": {"reports": [{"title": "深度报告", "rating": "买入"}]},
            "source_chain": [{"provider": "ashare_direct.eastmoney_reports", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }

    def get_fund_flow_120d(self, _code):
        return {
            "status": "ok",
            "data": {"recent_20_main_net": 123.0, "sample": [{"date": "2026-06-01", "main_net": 123.0}]},
            "source_chain": [{"provider": "ashare_direct.stock_fund_flow_120d", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }

    def get_dragon_tiger_detail(self, _code):
        return {
            "status": "ok",
            "data": {
                "is_on_list": True,
                "recent_count": 1,
                "latest_date": "2026-06-01",
                "records": [{"date": "2026-06-01"}],
                "buy_seats": [{"name": "机构专用"}],
                "sell_seats": [],
                "institution_net_buy_wan": 100.0,
            },
            "source_chain": [{"provider": "ashare_direct.dragon_tiger_board", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }

    def get_lockup_expiry(self, _code):
        return {
            "status": "ok",
            "data": {"upcoming": [{"date": "2026-07-01"}], "history": []},
            "source_chain": [{"provider": "ashare_direct.lockup_expiry", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }

    def get_holder_changes(self, _code):
        return {
            "status": "ok",
            "data": {"holder_changes": [{"date": "2026-03-31", "holder_num": 10000}]},
            "source_chain": [{"provider": "ashare_direct.holder_num_change", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }

    def get_concept_blocks(self, _code):
        return {
            "status": "ok",
            "data": {"boards": [{"name": "白酒", "code": "BK001"}], "concept_tags": ["白酒"]},
            "source_chain": [{"provider": "ashare_direct.eastmoney_concept_blocks", "result": "ok", "duration_ms": 1}],
            "errors": [],
        }


class _DisabledAShareAdapter(_DummyAShareAdapter):
    enabled = False


class TestFundamentalContextAShareDirect(unittest.TestCase):
    def _config(self, enabled=True):
        return SimpleNamespace(
            enable_fundamental_pipeline=True,
            fundamental_cache_ttl_seconds=0,
            fundamental_cache_max_entries=256,
            fundamental_stage_timeout_seconds=5.0,
            fundamental_fetch_timeout_seconds=1.0,
            fundamental_retry_max=1,
            ashare_direct_enabled=enabled,
            ashare_direct_eastmoney_min_interval=0,
            ashare_direct_timeout_seconds=1.0,
            ashare_direct_reports_max_pages=1,
        )

    def test_ashare_direct_data_merges_into_existing_blocks(self) -> None:
        manager = DataFetcherManager(fetchers=[])
        manager._ashare_direct_adapter = _DummyAShareAdapter()
        quote = SimpleNamespace(price=10.0, pe_ratio=20.0, pb_ratio=3.0, total_mv=1e11, circ_mv=8e10)
        bundle = {"status": "not_supported", "growth": {}, "earnings": {}, "institution": {}, "source_chain": [], "errors": []}

        with patch("src.config.get_config", return_value=self._config()), \
                patch.object(manager, "get_realtime_quote", return_value=quote), \
                patch.object(manager._fundamental_adapter, "get_fundamental_bundle", return_value=bundle), \
                patch.object(manager, "get_capital_flow_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_dragon_tiger_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_board_context", return_value=manager._build_fundamental_block("not_supported")):
            ctx = manager.get_fundamental_context("600519")

        valuation = ctx["valuation"]["data"]
        self.assertEqual(valuation["forecast_eps_current_year"], 2.0)
        self.assertEqual(valuation["forecast_eps_next_year"], 3.0)
        self.assertEqual(valuation["forecast_analyst_count"], 8)
        self.assertEqual(valuation["forward_pe"], 5.0)
        self.assertEqual(valuation["eps_cagr_pct"], 50.0)
        self.assertEqual(valuation["peg"], 0.1)
        self.assertEqual(ctx["earnings"]["data"]["research_reports"][0]["title"], "深度报告")
        self.assertEqual(ctx["capital_flow"]["data"]["stock_flow_detail"]["recent_20_main_net"], 123.0)
        self.assertEqual(ctx["dragon_tiger"]["data"]["institution_net_buy_wan"], 100.0)
        self.assertEqual(ctx["institution"]["data"]["lockup_expiry"]["upcoming"][0]["date"], "2026-07-01")
        self.assertEqual(ctx["institution"]["data"]["holder_changes"][0]["holder_num"], 10000)
        self.assertEqual(ctx["belong_boards"], [{"name": "白酒", "code": "BK001"}])

    def test_disabled_adapter_leaves_context_unmodified(self) -> None:
        manager = DataFetcherManager(fetchers=[])
        manager._ashare_direct_adapter = _DisabledAShareAdapter()
        quote = SimpleNamespace(price=10.0, pe_ratio=20.0, pb_ratio=3.0, total_mv=1e11, circ_mv=8e10)
        bundle = {"status": "not_supported", "growth": {}, "earnings": {}, "institution": {}, "source_chain": [], "errors": []}
        with patch("src.config.get_config", return_value=self._config(enabled=False)), \
                patch.object(manager, "get_realtime_quote", return_value=quote), \
                patch.object(manager._fundamental_adapter, "get_fundamental_bundle", return_value=bundle), \
                patch.object(manager, "get_capital_flow_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_dragon_tiger_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_board_context", return_value=manager._build_fundamental_block("not_supported")):
            ctx = manager.get_fundamental_context("600519")
        self.assertNotIn("forecast_eps_current_year", ctx["valuation"]["data"])
        self.assertNotIn("research_reports", ctx["earnings"]["data"])

    def test_request_scoped_config_controls_ashare_direct_when_global_differs(self) -> None:
        runtime_config = self._config(enabled=True)
        global_config = self._config(enabled=False)
        manager = DataFetcherManager(fetchers=[], config=runtime_config)
        manager._ashare_direct_adapter = _DummyAShareAdapter()
        quote = SimpleNamespace(price=10.0, pe_ratio=20.0, pb_ratio=3.0, total_mv=1e11, circ_mv=8e10)
        bundle = {"status": "not_supported", "growth": {}, "earnings": {}, "institution": {}, "source_chain": [], "errors": []}

        with patch("src.config.get_config", return_value=global_config), \
                patch.object(manager, "get_realtime_quote", return_value=quote), \
                patch.object(manager._fundamental_adapter, "get_fundamental_bundle", return_value=bundle), \
                patch.object(manager, "get_capital_flow_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_dragon_tiger_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_board_context", return_value=manager._build_fundamental_block("not_supported")):
            ctx = manager.get_fundamental_context("600519")

        self.assertEqual(ctx["valuation"]["data"]["forecast_eps_current_year"], 2.0)
        self.assertEqual(ctx["earnings"]["data"]["research_reports"][0]["title"], "深度报告")

    def test_runtime_disabled_ashare_direct_ignores_enabled_global_config(self) -> None:
        runtime_config = self._config(enabled=False)
        global_config = self._config(enabled=True)
        manager = DataFetcherManager(fetchers=[], config=runtime_config)
        quote = SimpleNamespace(price=10.0, pe_ratio=20.0, pb_ratio=3.0, total_mv=1e11, circ_mv=8e10)
        bundle = {"status": "not_supported", "growth": {}, "earnings": {}, "institution": {}, "source_chain": [], "errors": []}

        with patch("src.config.get_config", return_value=global_config), \
                patch.object(manager, "get_realtime_quote", return_value=quote), \
                patch.object(manager._fundamental_adapter, "get_fundamental_bundle", return_value=bundle), \
                patch.object(manager, "get_capital_flow_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_dragon_tiger_context", return_value=manager._build_fundamental_block("not_supported")), \
                patch.object(manager, "get_board_context", return_value=manager._build_fundamental_block("not_supported")):
            ctx = manager.get_fundamental_context("600519")

        self.assertNotIn("forecast_eps_current_year", ctx["valuation"]["data"])
        self.assertNotIn("research_reports", ctx["earnings"]["data"])


if __name__ == "__main__":
    unittest.main()
