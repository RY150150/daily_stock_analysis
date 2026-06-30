# -*- coding: utf-8 -*-
"""Tests for A-share direct adapter first-phase endpoints."""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
if "fake_useragent" not in sys.modules:
    sys.modules["fake_useragent"] = MagicMock()

from data_provider.ashare_direct_adapter import AShareDirectAdapter, EastMoneyClient, is_a_share_stock


class _DummyResponse:
    def __init__(self, payload=None, text="", status_code=200):
        self._payload = payload or {}
        self.text = text
        self.status_code = status_code
        self.encoding = "utf-8"

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _DummyClient:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.payloads:
            return _DummyResponse({})
        item = self.payloads.pop(0)
        if isinstance(item, Exception):
            raise item
        return _DummyResponse(item)


class _DummySession:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return _DummyResponse({"ok": True})


class TestAShareDirectAdapter(unittest.TestCase):
    def test_is_a_share_stock_excludes_etf_and_offshore(self) -> None:
        self.assertTrue(is_a_share_stock("600519"))
        self.assertTrue(is_a_share_stock("SZ000001"))
        self.assertFalse(is_a_share_stock("510300"))
        self.assertFalse(is_a_share_stock("HK00700"))
        self.assertFalse(is_a_share_stock("AAPL"))

    def test_eastmoney_client_uses_session_and_headers(self) -> None:
        session = _DummySession()
        client = EastMoneyClient(min_interval=0, session=session)
        response = client.get("https://example.test", params={"a": "1"})
        self.assertEqual(response.json(), {"ok": True})
        self.assertIn("User-Agent", session.headers)
        self.assertEqual(session.calls[0][1]["params"], {"a": "1"})

    def test_reports_parse_compact_records(self) -> None:
        client = _DummyClient([
            {
                "data": [
                    {
                        "title": "深度报告",
                        "publishDate": "2026-06-01 00:00:00",
                        "orgSName": "某券商",
                        "emRatingName": "买入",
                        "infoCode": "ABC",
                        "predictThisYearEps": "2.5",
                        "predictNextYearEps": "3.0",
                    }
                ],
                "TotalPage": 1,
            }
        ])
        adapter = AShareDirectAdapter(client=client, reports_max_pages=1)
        result = adapter.get_research_reports("600519")
        self.assertEqual(result["status"], "ok")
        report = result["data"]["reports"][0]
        self.assertEqual(report["title"], "深度报告")
        self.assertEqual(report["organization"], "某券商")
        self.assertEqual(report["predict_this_year_eps"], 2.5)

    def test_concept_blocks_parse_diff_dict(self) -> None:
        client = _DummyClient([
            {"data": {"diff": {"0": {"f14": "白酒", "f12": "BK001", "f3": "1.2", "f128": "贵州茅台"}}}}
        ])
        adapter = AShareDirectAdapter(client=client)
        result = adapter.get_concept_blocks("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["boards"][0]["name"], "白酒")
        self.assertEqual(result["data"]["concept_tags"], ["白酒"])

    def test_fund_flow_120d_summary(self) -> None:
        client = _DummyClient([
            {"data": {"klines": ["2026-06-01,100,1,2,30,40", "2026-06-02,200,2,3,40,50"]}}
        ])
        adapter = AShareDirectAdapter(client=client)
        result = adapter.get_fund_flow_120d("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["recent_20_main_net"], 300.0)
        self.assertEqual(result["data"]["latest"]["date"], "2026-06-02")

    def test_stock_info_parses_eastmoney_payload(self) -> None:
        client = _DummyClient([
            {"data": {"f57": "600519", "f58": "贵州茅台", "f127": "白酒", "f116": "100000000", "f117": "90000000", "f189": "20010827"}}
        ])
        adapter = AShareDirectAdapter(client=client)
        result = adapter.get_stock_info("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["industry"], "白酒")
        self.assertEqual(result["data"]["total_mv"], 100000000.0)

    def test_margin_trading_parse_records(self) -> None:
        client = _DummyClient([
            {"result": {"data": [{"DATE": "2026-06-01 00:00:00", "RZYE": 1, "RZRQYE": 3}]}}
        ])
        adapter = AShareDirectAdapter(client=client)
        result = adapter.get_margin_trading("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["records"][0]["date"], "2026-06-01")
        self.assertEqual(result["data"]["records"][0]["margin_balance"], 3)

    def test_stock_news_parses_jsonp(self) -> None:
        text = 'jQuery_news({"result":{"cmsArticleWebOld":[{"title":"<em>新闻</em>","content":"正文","date":"2026-06-01","mediaName":"东财","url":"u"}]}})'
        client = _DummyClient([])
        client.get = MagicMock(return_value=_DummyResponse(text=text))
        adapter = AShareDirectAdapter(client=client)
        result = adapter.get_stock_news("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["news"][0]["title"], "新闻")

    def test_iwencai_without_key_is_not_supported(self) -> None:
        with patch.dict(os.environ, {"IWENCAI_API_KEY": ""}, clear=False):
            adapter = AShareDirectAdapter(client=_DummyClient([]))
            result = adapter.iwencai_search("白酒")
        self.assertEqual(result["status"], "not_supported")

    def test_eps_forecast_parses_html_table(self) -> None:
        html = """
        <table>
          <tr><th>年度</th><th>预测机构数</th><th>均值</th></tr>
          <tr><td>2026</td><td>12</td><td>2.5</td></tr>
          <tr><td>2027</td><td>10</td><td>3.0</td></tr>
        </table>
        """
        with patch("requests.get", return_value=_DummyResponse(text=html)):
            adapter = AShareDirectAdapter(client=_DummyClient([]))
            result = adapter.get_eps_forecast("600519")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["forecast_eps_current_year"], 2.5)
        self.assertEqual(result["data"]["forecast_eps_next_year"], 3.0)
        self.assertEqual(result["data"]["forecast_analyst_count"], 12)

    def test_non_a_share_returns_not_supported(self) -> None:
        adapter = AShareDirectAdapter(client=_DummyClient([]))
        result = adapter.get_research_reports("AAPL")
        self.assertEqual(result["status"], "not_supported")

    def test_endpoint_exception_is_fail_open(self) -> None:
        adapter = AShareDirectAdapter(client=_DummyClient([RuntimeError("boom")]))
        result = adapter.get_concept_blocks("600519")
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["errors"])


if __name__ == "__main__":
    unittest.main()
