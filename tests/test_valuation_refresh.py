"""Production adapters with fixture pages; these tests never contact a market feed."""
from contextlib import redirect_stdout
from datetime import datetime
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_market as market
import fetch_daily_market as daily
import fetch_market_resilient as resilient
import valuation

DAY = "2026-12-25"
PREVIOUS = "2026-12-24"
CODES = ["000001", "000002", "000003"]


def dated(code, day=DAY, pages=1):
    return {"result": {"pages": pages, "data": [{
        "SECURITY_CODE": code, "TRADE_DATE": day + " 00:00:00",
        "PE_TTM": 12.5, "PB_MRQ": 2, "TOTAL_MARKET_CAP": 1000,
    }]}}


def listed(code, stamp=20261225, total=1):
    return {"data": {"total": total, "diff": [
        {"f12": code, "f297": stamp, "f23": 2.1, "f9": 11, "f20": 1000}]}}


def previous(stamp):
    return {"fundamentals": {"valuation_date": stamp, "pb": 1.1,
                             "pe_dynamic": 20, "report_date": "2026-09-30"}}


class ValuationRefreshTests(unittest.TestCase):
    def fetch(self, handler):
        def request(url, params, **kwargs):
            response = Mock()
            response.json.return_value = handler(params)
            return response
        errors = []
        with patch.object(market.requests, "get", side_effect=request), patch.object(market.time, "sleep"):
            rows = market.fetch_eastmoney_valuation_snapshot(CODES, DAY, errors)
        return rows, errors

    def test_list_page_two_fails_both_hosts_only_that_page_retried(self):
        calls = []
        def handler(p):
            if "reportName" in p:
                self.assertIn(DAY, p["filter"])
                return dated("000002")
            if p["fs"] == "m:1+t:2":
                return listed("600000")
            calls.append(p["pn"])
            if p["pn"] == 2:
                raise market.requests.HTTPError("502")
            return listed(CODES[p["pn"] - 1], total=210)
        rows, errors = self.fetch(handler)
        self.assertEqual(calls, [1, 2, 2, 3])
        self.assertEqual(set(rows), set(CODES))
        self.assertEqual(rows["000002"]["pe_ttm"], 12.5)
        self.assertEqual(len(errors), 1)
        self.assertIn("page=2", errors[0])

    def test_first_page_outage_and_wrong_date_host_do_not_poison_rest(self):
        calls = []
        def handler(p):
            if "pageNumber" in p:
                if p["pageNumber"] == 1:
                    raise market.requests.Timeout("timed out")
                return dated("000002", pages=2)
            calls.append(p["fs"])
            if p["fs"] == "m:1+t:2":
                return listed("600000")
            return listed("000001", 20261224 if len(calls) == 1 else 20261225)
        rows, errors = self.fetch(handler)
        self.assertEqual(len(errors), 1)
        self.assertIn("dated:page=1", errors[0])
        self.assertEqual(rows["000002"]["pe_ttm"], 12.5)
        self.assertEqual(rows["000001"]["pb"], 2.1)
        self.assertEqual(calls.count("m:0+t:6"), 2)

    def test_dated_page_failure_retains_neighbors_and_list(self):
        calls = []
        def handler(p):
            if "pn" in p:
                return listed("000002")
            n = p["pageNumber"]
            calls.append(n)
            return {"result": None} if n == 2 else dated(CODES[n - 1], pages=3)
        rows, errors = self.fetch(handler)
        self.assertEqual(calls, [1, 2, 2, 3])
        self.assertEqual(len(errors), 1)
        self.assertEqual(rows["000002"]["pe_dynamic"], 11)
        self.assertEqual(rows["000003"]["pe_ttm"], 12.5)

    def test_date_filter_does_not_substitute_for_response_date(self):
        def handler(p):
            if "pn" in p:
                return listed("000001", None)
            return dated("000001", PREVIOUS)
        rows, errors = self.fetch(handler)
        self.assertFalse(rows)
        self.assertTrue(errors)

    def test_delayed_list_does_not_override_dated_pb(self):
        rows, errors = self.fetch(lambda p: listed("000001", 20261224)
                                  if "pn" in p else dated("000001"))
        self.assertEqual(rows["000001"]["pb"], 2)
        self.assertNotIn("pe_dynamic", rows["000001"])
        self.assertTrue(errors)

    def test_correct_date_preserves_original_pb_preference(self):
        rows, errors = self.fetch(lambda p: listed("000001") if "pn" in p else dated("000001"))
        self.assertFalse(errors)
        self.assertEqual(rows["000001"]["pb"], 2.1)
        self.assertEqual(rows["000001"]["pe_ttm"], 12.5)

    def test_trading_calendar_handles_holiday_and_weekend(self):
        fake = Mock()
        fake.tool_trade_date_hist_sina.return_value = {"trade_date": [
            "2026-09-30", "2026-10-09", "2026-10-12"]}
        with patch.dict(sys.modules, {"akshare": fake}):
            self.assertEqual(valuation.previous_session("2026-10-09"), "2026-09-30")
            self.assertEqual(valuation.previous_session("2026-10-12"), "2026-10-09")
            with self.assertRaises(ValueError):
                valuation.previous_session("2026-10-10")

    def test_only_one_session_never_reset_original_date(self):
        codes = ["a", "b", "c", "d", "e"]
        old = dict(zip(codes, map(previous, [PREVIOUS, "2026-12-11", None, "2026-12-28", DAY])))
        rows = {k: {} for k in codes}
        with patch.object(valuation, "previous_session", return_value=PREVIOUS) as cal:
            stats = valuation.apply_snapshot(rows, old, {}, DAY, [])
            cal.assert_called_once()
        self.assertEqual(stats["valuation_fresh_usable"], 0)
        self.assertEqual(stats["valuation_stale_fallback"], 2)
        self.assertEqual(stats["valuation_out_of_window"], 3)
        self.assertEqual(rows["a"]["valuation_date"], PREVIOUS)
        for code in "bcd":
            self.assertIsNone(rows[code]["pb"])
            self.assertIsNone(rows[code]["valuation_date"])
        self.assertTrue(valuation.in_window(PREVIOUS, DAY, PREVIOUS))
        self.assertFalse(valuation.in_window(PREVIOUS, DAY, None))
        self.assertFalse(valuation.in_window("2026-12-11", DAY, PREVIOUS))
        self.assertFalse(valuation.in_window("2026-12-28", DAY, "2026-12-28"))
        self.assertFalse(valuation.in_window(None, DAY, None))
        with patch.object(valuation, "previous_session", return_value=DAY):
            next_rows = {"a": {}}
            valuation.apply_snapshot(next_rows, {"a": {"fundamentals": rows["a"]}}, {}, "2026-12-28", [])
        self.assertIsNone(next_rows["a"]["pb"])

    def test_unknown_calendar_and_cap_only_fail_closed(self):
        errors = []
        with patch.object(valuation, "previous_session", side_effect=ValueError):
            stats = valuation.apply_snapshot({"x": {}}, {"x": previous(PREVIOUS)},
                {"x": {"market_cap": 3, "valuation_date": DAY}}, DAY, errors)
        self.assertEqual(stats["valuation_usable"], 0)
        self.assertIn("calendar", errors[0])

    def test_daily_and_weekly_do_not_relabel_old_fields(self):
        code = CODES[0]
        old = {code: previous(PREVIOUS)}
        new = {code: {"valuation_date": DAY, "source": "dated", "pe_ttm": 14}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(market, "fetch_eastmoney_valuation_snapshot",
                return_value=new), patch.object(market, "fetch_eastmoney_financial_snapshot",
                return_value={code: {"report_date": "2026-09-30"}}):
            path = Path(tmp) / "latest.json"
            path.write_text(json.dumps({"stocks": old}))
            with patch.object(market, "LATEST_PATH", path):
                weekly = market.build_fundamentals([code], trade_date=DAY, now=datetime.now())
                week_day = daily.build_daily_fundamentals([code], old, DAY)
        for rows, stats in (weekly, week_day):
            self.assertEqual(rows[code]["report_date"], "2026-09-30")
            self.assertEqual(rows[code]["pe_ttm"], 14)
            self.assertIsNone(rows[code]["pe_dynamic"])
            self.assertIsNone(rows[code]["pb"])
            self.assertEqual(stats["valuation_fresh_usable"], 1)
            self.assertEqual(stats["valuation_fresh_coverage"], 1)
            self.assertEqual(stats["valuation_fresh_by_field"],
                             {"pe_ttm": 1, "pe_dynamic": 0, "pb": 0, "market_cap": 0})

    def test_field_gap_warns_even_if_total_coverage_is_complete(self):
        stats = {"valuation_fresh_usable": 100, "valuation_usable": 100,
                 "valuation_fresh_by_field": {"pe_ttm": 100, "pb": 100, "pe_dynamic": 12}}
        with redirect_stdout(io.StringIO()) as log:
            valuation.check_coverage(stats, 100)
        self.assertIn("::warning", log.getvalue())
        self.assertIn("pe_dynamic=12/100", log.getvalue())

    def test_fallback_warns_retries_and_expired_coverage_blocks(self):
        stats = {"valuation_fresh_usable": 0, "valuation_stale_fallback": 95, "valuation_usable": 95}
        self.assertFalse(valuation.fresh_enough(stats, 100))
        with redirect_stdout(io.StringIO()) as stream:
            valuation.check_coverage(stats, 100)
            self.assertIn("::warning", stream.getvalue())
            with self.assertRaisesRegex(SystemExit, "VALUATION_COVERAGE_FAILED"):
                valuation.check_coverage(stats, 101)
            with self.assertRaises(SystemExit):
                valuation.check_coverage({**stats, "valuation_usable": 100}, 100)


class DynamicPETests(unittest.TestCase):
    def setUp(self):
        self.financial = {"report_date": "2026-09-30", "notice_date": "2026-10-28",
                          "net_profit": 75, "deduct_net_profit": 4}
        self.dated = {"market_cap": 1000, "pe_ttm": 13, "pb": 2,
                      "source": "dated", "valuation_date": DAY}
        self.quote = {"date": DAY, "time": "15:00:01", "pe_dynamic": 10.01, "price": 11}

    def resolve(self, snapshot, quote):
        row = dict(self.financial)
        stats = valuation.apply_snapshot({"a": row}, {}, {"a": snapshot}, DAY, [], tencent={"a": quote})
        return row, stats

    def test_source_order_and_fields_do_not_cross_dates(self):
        row, stats = self.resolve({**self.dated, "pe_dynamic": -6}, self.quote)
        self.assertEqual(row["pe_dynamic"], -6)
        self.assertEqual(stats["pe_dynamic_sources"], {"eastmoney_f9": 1})
        row, stats = self.resolve(self.dated, self.quote)
        self.assertEqual(row["pe_dynamic"], 10.01)
        self.assertEqual(row["sources"]["pe_dynamic"], "tencent_dynamic")
        self.assertEqual(stats["pe_dynamic_disagreements"], 0)
        self.assertEqual((row["pb"], row["pe_ttm"], row["market_cap"]), (2, 13, 1000))
        row, stats = self.resolve({**self.dated, "valuation_date": PREVIOUS}, self.quote)
        self.assertEqual(row["valuation_date"], DAY)
        self.assertEqual(row["pe_dynamic"], 10.01)
        self.assertIsNone(row["pb"])
        self.assertIsNone(row["market_cap"])
        row, _ = self.resolve({**self.dated, "valuation_date": PREVIOUS}, {})
        self.assertIsNone(row["pe_dynamic"])

    def test_unusable_tencent_falls_through_to_parent_profit(self):
        for change in ({"date": PREVIOUS}, {"date": "2026-12-28"}, {"time": "14:59:59"},
                       {"time": None}, {"pe_dynamic": None}, {"pe_dynamic": float("nan")},
                       {"pe_dynamic": 0}, {"price": 0}):
            with self.subTest(change=change):
                row, stats = self.resolve(self.dated, {**self.quote, **change})
                self.assertEqual(row["pe_dynamic"], 10.0)
                self.assertEqual(stats["pe_dynamic_sources"], {"calculated_annualized_parent_profit": 1})

    def test_disagreement_is_audit_only(self):
        row, stats = self.resolve(self.dated, {**self.quote, "pe_dynamic": -8.11})
        self.assertEqual(row["pe_dynamic"], -8.11)
        self.assertIn("valuation_pe_dynamic_disagreement", row["warnings"])
        self.assertEqual(stats["pe_dynamic_disagreements"], 1)
        self.assertEqual(stats["valuation_fresh_usable"], 1)

    def test_quarterly_annualization_losses_and_revision_dates(self):
        for quarter, end in enumerate(("03-31", "06-30", "09-30", "12-31"), 1):
            f = {"report_date": "2025-" + end, "notice_date": "2026-03-18", "net_profit": -100}
            self.assertEqual(valuation.annualized_pe(1200, f, DAY), -3 * quarter)
        for cap in (None, 0, -200, float("nan")):
            self.assertIsNone(valuation.annualized_pe(cap, self.financial, DAY))
        for bad in ({"net_profit": 0}, {"net_profit": None}, {"net_profit": True},
                    {"net_profit": float("inf")}, {"report_date": "2026-07-01"},
                    {"report_date": "2026-12-31"}, {"notice_date": None},
                    {"notice_date": "2026-12-26"}, {"financial_update_date": "2026-12-26"},
                    {"core_profit_update_date": "2026-12-26"}):
            self.assertIsNone(valuation.annualized_pe(1000, {**self.financial, **bad}, DAY))

    def test_quote_adapter_reuses_one_request_and_ignores_other_ratios(self):
        provider = Mock()
        provider.market_snapshot.return_value = {
            "sz000001": {"now": 11, "datetime": datetime(2026, 12, 25, 15, 1),
                         "PE": 100, "市盈(静)": 88, "市盈(动)": "10.01"},
            "sz000002": {"now": 3, "PE": 100, "市盈(静)": 88},
        }
        with patch.dict(sys.modules, {"easyquotation": Mock(use=Mock(return_value=provider))}):
            quotes = resilient.fetch_easyquotation_snapshot("tencent")
        provider.market_snapshot.assert_called_once_with(prefix=True)
        self.assertEqual(quotes["000001"]["pe_dynamic"], 10.01)
        self.assertIsNone(quotes["000002"]["pe_dynamic"])
        self.assertEqual(self.resolve({}, quotes["000001"])[0]["pe_dynamic"], 10.01)

    def test_daily_weekly_identical_with_tencent_and_without_list(self):
        code = "000001"
        old = {code: {"fundamentals": {**self.financial, "pe_dynamic": 80,
                                      "valuation_date": PREVIOUS, "market_cap": 8000}}}
        quotes = {code: self.quote}
        with tempfile.TemporaryDirectory() as tmp, patch.object(market, "fetch_eastmoney_valuation_snapshot",
                return_value={code: self.dated}), patch.object(market, "fetch_eastmoney_financial_snapshot",
                return_value={code: self.financial}), patch.object(market, "LATEST_PATH", Path(tmp) / "latest.json"):
            for quote, expected in ((quotes, 10.01), ({}, 10.0)):
                weekly = market.build_fundamentals([code], trade_date=DAY, now=datetime.now(), tencent=quote)
                weekday = daily.build_daily_fundamentals([code], old, DAY, tencent=quote)
                for rows, stats in (weekly, weekday):
                    self.assertEqual(rows[code]["pe_dynamic"], expected)
                    self.assertEqual(rows[code]["market_cap"], 1000)
                    self.assertEqual(stats["valuation_fresh_by_field"]["pe_dynamic"], 1)
                    self.assertEqual(stats["valuation_stale_fallback"], 0)
