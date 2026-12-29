import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, "scripts")
import intraday_focus_history as h

DATES = ["2026-11-0" + str(i) for i in (2, 3, 4, 5, 6)]


def row(code="002815", dates=DATES, provider="tencent"):
    return {"code": code, "trade_date": dates[-1], "provider": provider,
            "daily": [{"date": d, "main_net_cny": 100, "amount_cny": 1000} for d in dates]}


class FocusHistoryTests(unittest.TestCase):
    def test_formal_snapshot_rejects_legacy_envelopes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "research").mkdir()
            path = root / "research/intraday_focus_snapshot.json"
            row = {"schema_version": h.FOCUS_SCHEMA_VERSION, "result_kind": h.FOCUS_RESULT_KIND,
                   "mode": h.FOCUS_MODE, "research_only": True,
                   "trade_date": "2026-12-01", "slot": "2026-12-01T09:37:00+08:00",
                   "started_at": "2026-12-01T09:37:10+08:00",
                   "finished_at": "2026-12-01T09:38:00+08:00", "run_id": "123-1", "stocks": {}}
            def write(value):
                path.write_text(json.dumps(value), encoding="utf-8")
            write(row)
            self.assertEqual(h.previous_snapshot(root, "2026-12-01"), row)
            self.assertEqual(h.previous_snapshot(root, "2026-11-30"), {})
            write({**row, "research_only": False})
            self.assertEqual(h.previous_snapshot(root, "2026-12-01"), {})
            legacy = {**row, "schema_version": 2, "result_kind": "a_share_intraday_focus_shadow",
                      "mode": "SHADOW", "production_eligible": False}
            legacy.pop("research_only")
            write(legacy)
            self.assertEqual(h.previous_snapshot(root, "2026-12-01"), {})
            self.assertEqual(h.previous_snapshot(root), {})
            self.assertEqual(h.previous_snapshot(root, "2026-12-02"), {})
            write(row)
            self.assertEqual(h.previous_snapshot(root, "2026-12-02"), row)
            write(legacy)
            self.assertIsNone(h.cached_history(legacy, "sz002815", DATES, "2026-12-02"))
            write({**legacy, "production_eligible": True})
            self.assertEqual(h.previous_snapshot(root, "2026-12-02"), {})

    def test_valid_partial_windows(self):
        x = h.checked_history(row(), "sz002815", DATES, "FORMAL_FROZEN_ADMISSION")
        self.assertEqual(x["coverage"], "PARTIAL")
        self.assertEqual(x["windows"]["5"]["net_pct"], 10)
        self.assertEqual(x["windows"]["20"]["status"], "UNKNOWN")

    def test_reject_wrong_identity_and_date_and_gap(self):
        for bad in (row("002816"), {**row(), "trade_date": "2026-11-05"},
                    {**row(), "daily": [*row()["daily"][:-1], row()["daily"][0]]}):
            with self.assertRaises(ValueError):
                h.checked_history(bad, "sz002815", DATES, "FORMAL_FROZEN_ADMISSION")

    def test_frozen_exact_formal_sha_and_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"research/trend_buy_candidates").mkdir(parents=True)
            admission = {"trade_date": DATES[-1], "fund_flow": {"trade_date": DATES[-1],
                "groups": [{"status": "VERIFIED", "provider": "tencent", "stocks": {"002815": row()}}]}}
            raw = json.dumps(admission).encode()
            (root/"research/trend_buy_candidates/latest.json").write_bytes(raw)
            formal_path = root/"research/trend_buy_formal_result.json"
            formal = {"trade_date": DATES[-1], "run_id": "paired",
                "fresh_mainline_provenance": {"company_research_admission_sha": h.blob_sha(raw)}}
            formal_path.write_text(json.dumps(formal))
            result = h.frozen_histories(root, DATES[-1], ["sz002815", "sh600105"], DATES, "paired")
            self.assertEqual(list(result), ["sz002815"])
            self.assertEqual(result["sz002815"]["admission_blob_sha"], h.blob_sha(raw))
            self.assertEqual(h.frozen_histories(root, DATES[-1], ["sz002815"], DATES, "wrong"), {})
            formal["fresh_mainline_provenance"]["company_research_admission_sha"] = "wrong"
            formal_path.write_text(json.dumps(formal))
            self.assertEqual(h.frozen_histories(root, DATES[-1], ["sz002815"], DATES, "paired"), {})

    def test_actual_checked_in_pair_replay(self):
        root = Path(__file__).resolve().parents[1]
        formal = h.load(root/"research/trend_buy_formal_result.json")
        admission = h.load(root/"research/trend_buy_candidates/latest.json")
        if formal["trade_date"] != admission["trade_date"]:
            self.skipTest("current formal/admission are not paired")
        # Replay only the actual recorded dates; production uses the exchange calendar.
        group = next(g for g in admission["fund_flow"]["groups"] if g["status"] == "VERIFIED")
        code, stock = next(iter(group["stocks"].items()))
        sym = ("sh" if code.startswith("6") else "sz") + code
        dates = [r["date"] for r in stock["daily"]]
        result = h.frozen_histories(root, formal["trade_date"], [sym], dates, formal["run_id"])
        self.assertIn(sym, result)
        self.assertEqual(result[sym]["daily"][-1]["date"], formal["trade_date"])
        self.assertEqual(len(result[sym]["daily"]), len(dates))

    def test_completed_history_excludes_current_and_validates_amount(self):
        code = "002815"
        quotes = {d: {"close": 10, "amount": 1000} for d in DATES}
        dates = DATES + ["2026-11-09"]
        lines = [d+",100,-40,-60,40,60,10,-4,-6,4,6,10,0" for d in dates]
        response = {"rc":0,"data":{"code":code,"market":0,"klines":lines}}
        with patch.object(h.frozen,"actual_quotes",return_value=quotes), patch.object(h.probe,"get",
            side_effect=[TimeoutError(), (json.dumps(response),dt.datetime(2026,11,9,10,37,tzinfo=h.probe.TZ))]):
            x=h.fetch_completed_history("sz"+code,DATES)
        self.assertEqual(len(x["daily"]),5)
        self.assertEqual(x["daily"][-1]["date"],DATES[-1])
        self.assertEqual(x["provider"],"eastmoney")

    def test_no_cross_provider_mixing_and_failure_isolation(self):
        old = h.checked_history(row(), "sz002815", DATES, "FORMAL_FROZEN_ADMISSION")
        with patch.object(h,"fetch_completed_history",side_effect=OSError("failed")):
            self.assertEqual(h.resolve_history("sz002815",DATES,"2026-11-09",{"sz002815":old},{}),old)
            with self.assertRaisesRegex(ValueError,"HISTORY_SOURCE_UNAVAILABLE"):
                h.resolve_history("sh600105",DATES,"2026-11-09",{},{})

    def test_complete_frozen_avoids_network(self):
        dates = [(dt.date(2026,10,1)+dt.timedelta(days=i)).isoformat() for i in range(20)]
        old = h.checked_history(row(dates=dates),"sz002815",dates,"FORMAL_FROZEN_ADMISSION")
        with patch.object(h,"fetch_completed_history") as fetch:
            self.assertEqual(h.resolve_history("sz002815",dates,"2026-10-21",{"sz002815":old},{}),old)
            fetch.assert_not_called()

    def test_same_day_cache_only(self):
        old = h.checked_history(row(provider="eastmoney"),"sz002815",DATES,"COMPLETED_SESSION_FETCH")
        prev={"trade_date":"2026-11-09","expected_baseline_date":DATES[-1],"stocks":{"sz002815":{"historical_fund_flow":{"data":old}}}}
        self.assertIsNotNone(h.cached_history(prev,"sz002815",DATES,"2026-11-09"))
        self.assertIsNone(h.cached_history(prev,"sz002815",DATES,"2026-11-10"))

    def test_archive_rejects_retired_fields_and_preserves_current_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"research").mkdir()
            path=root/"research/intraday_crossday_archive.json"
            old={"schema_version":1,"result_kind":"a_share_intraday_crossday_archive","days":[
                {"trade_date":"2026-11-05","trends":{},"stocks":{"002815":{"price_behavior":"normal","scan_at":"old","holding_action":"hold"}}}]}
            path.write_text(json.dumps(old))
            rejected, context, status=h.archive_context(root,{},"2026-11-09",["sz002815"])
            self.assertIsNone(rejected)
            self.assertEqual(status,"ARCHIVE_UNAVAILABLE")
            self.assertEqual(context,{"sz002815":[]})
            old["days"]=[{"trade_date":"2026-11-05","focus_stocks":{}}]
            path.write_text(json.dumps(old))
            previous={"trade_date":"2026-11-06","run_id":"run","slot":"2026-11-06T14:27:00+08:00","stocks":{
                "sz002815":{"core_gate":"CORE_VALID","components":{"tencent_quote":{"data":{
                    "quality":"LIVE","quote_at":"2026-11-06T14:27:30+08:00","price":10,"change_pct":1,"symbol":"sz002815"}}},
                    "metrics":{"same_time_volume_ratio":1.1},"cost":9,"position":100},
                "sh600105":{"core_gate":"QUOTE_UNAVAILABLE"}}}
            archive, context, status=h.archive_context(root,previous,"2026-11-09",["sz002815","sh600105"])
            self.assertEqual(status,"AVAILABLE")
            self.assertEqual(archive["days"][0],old["days"][0])
            self.assertEqual(len(context["sz002815"]),1)
            self.assertEqual(context["sh600105"],[])
            observation=archive["days"][1]["focus_stocks"]["002815"]
            self.assertEqual(observation["basis"],"LAST_VALID_FOCUS_SCAN_NOT_OFFICIAL_CLOSE")
            self.assertNotIn("cost",observation)
            self.assertNotIn("position",observation)
            self.assertNotIn("legacy_research",context["sz002815"][0])
            self.assertEqual(context["sz002815"][0]["trade_date"],"2026-11-06")
            self.assertEqual(json.loads(path.read_text()),old)

    def test_neutral_research_is_hypothesis_and_today_is_not_crossday(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"research").mkdir()
            def research(d):
                return {"basis":"AI_MARKET_HYPOTHESIS_NOT_FACT","source_run_id":"run",
                        "slot":d+"T14:27:00+08:00","scan_at":d+"T14:29:00+08:00",
                        "trend_stage":"DIVERGING","hypothesis_update":"REVISED","flags":["VOLUME_CONFLICT"]}
            old=research("2026-11-06"); today=research("2026-11-09")
            archive={"schema_version":1,"result_kind":"a_share_intraday_crossday_archive","days":[
                {"trade_date":"2026-11-06","focus_research":{"002815":old}},
                {"trade_date":"2026-11-09","focus_research":{"002815":today}}]}
            (root/"research/intraday_crossday_archive.json").write_text(json.dumps(archive))
            updated, context, status=h.archive_context(root,{},"2026-11-09",["sz002815"])
            self.assertEqual(updated,archive)
            self.assertEqual(len(context["sz002815"]),1)
            self.assertEqual(context["sz002815"][0]["focus_research"],old)
            self.assertIsNone(h.checked_research({**old,"holding_action":"sell"},"2026-11-06"))
            self.assertIsNone(h.checked_research(today,"2026-11-06"))

    def test_first_research_creates_day_then_merges_without_overwriting_facts(self):
        day = "2026-12-29"
        prior = {"trade_date": "2026-12-28", "focus_stocks": {"600105": {"price": 10}}}
        archive = {"schema_version": 1, "result_kind": "a_share_intraday_crossday_archive", "days": [prior]}
        first = {"basis": "AI_MARKET_HYPOTHESIS_NOT_FACT", "source_run_id": "first",
                 "slot": day+"T09:37:00+08:00", "scan_at": day+"T09:39:31+08:00",
                 "trend_stage": "DIVERGING", "hypothesis_update": "REVISED", "flags": ["DATA_LIMITED"]}
        updates = {"002815": first, "600105": first}
        self.assertEqual(h.merge_focus_research(archive, day, {}), archive)
        created = h.merge_focus_research(archive, day, updates)
        self.assertEqual(archive["days"], [prior])
        self.assertEqual(created["days"], [prior, {"trade_date": day, "focus_stocks": {},
                                                  "focus_research": updates}])
        self.assertEqual(h.merge_focus_research(created, day, updates), created)

        # A later collection has filled in the morning observation.
        created["days"][1]["focus_stocks"]["600105"] = {"price": 11}
        later = {**first, "source_run_id": "second", "slot": day+"T10:37:00+08:00",
                 "scan_at": day+"T10:39:10+08:00", "trend_stage": "REPAIRING"}
        merged = h.merge_focus_research(created, day, {"600105": later})
        self.assertEqual(merged["days"], [prior, {"trade_date": day, "focus_stocks": {"600105": {"price": 11}},
                                                 "focus_research": {"002815": first, "600105": later}}])
        self.assertEqual(h.merge_focus_research(merged, day, updates), merged)
        self.assertEqual(created["days"][1]["focus_research"], updates)

    def test_research_does_not_rebuild_invalid_archive_or_create_invalid_day(self):
        day = "2026-12-29"
        archive = {"schema_version": 1, "result_kind": "a_share_intraday_crossday_archive", "days": []}
        with self.assertRaisesRegex(ValueError, "ARCHIVE_RESEARCH_INVALID"):
            h.merge_focus_research(archive, day, {"600105": {"holding_action": "sell"}})
        self.assertEqual(archive["days"], [])
        with self.assertRaisesRegex(ValueError, "ARCHIVE_SCHEMA"):
            h.merge_focus_research({}, day, {})
        with self.assertRaisesRegex(ValueError, "ARCHIVE_DUPLICATE_DATE"):
            h.merge_focus_research({**archive, "days": [{"trade_date": day}]*2}, day, {})

    def test_archive_research_time_is_not_quote_age(self):
        day="2026-12-01"
        record={"basis":"AI_MARKET_HYPOTHESIS_NOT_FACT","source_run_id":"run",
                "slot":day+"T13:17:00+08:00","scan_at":day+"T13:23:00+08:00",
                "trend_stage":"CONTINUING","hypothesis_update":"CONFIRMED","flags":[]}
        self.assertIsNotNone(h.checked_research(record,day))
        for invalid in ("13:16:59","14:27:00","15:00:00"):
            self.assertIsNone(h.checked_research({**record,"scan_at":day+"T"+invalid+"+08:00"},day))
        self.assertIsNone(h.checked_research({**record,"slot":day+"T13:17:01+08:00"},day))

    def test_calendar_sessions_and_future_exclusion(self):
        days=tuple(dt.date.fromisoformat(d) for d in DATES+["2026-11-09"])
        self.assertEqual(h.session_dates(days,DATES[-1]),DATES)
        with self.assertRaises(ValueError):
            h.session_dates(days,"2026-11-07")


    def test_upstream_stock_summary_adds_7d_without_breaking_research(self):
        from build_history import build_stock_summary
        rows = [{"date": f"2026-09-{d:02d}", "close": 100 + d,
                 "high": 101 + d, "low": 99 + d, "confidence": "high"}
                for d in range(15, 23)]
        data = build_stock_summary({"history": rows}, expected_trade_date="2026-09-22")
        self.assertAlmostEqual(data["close_change_7d_pct"], (122 / 115 - 1) * 100, places=4)
        self.assertIn("close_change_5d_pct", data)  # Other formal research remains untouched.
        self.assertEqual(build_stock_summary({"history": rows[:-1]},
                         expected_trade_date="2026-09-21")["close_change_7d_pct"], None)


class HistoryProviderTests(unittest.TestCase):
    sym = "sz002815"
    today = "2026-11-09"
    at = dt.datetime(2026, 11, 9, 10, 37, tzinfo=h.probe.TZ)
    dates = [(dt.date(2026, 11, 6) - dt.timedelta(days=i)).isoformat()
             for i in range(27, -1, -1) if (dt.date(2026, 11, 6) - dt.timedelta(days=i)).weekday() < 5]

    def setUp(self):
        self.quotes = {d: {"close": 10, "amount": 1000} for d in self.dates}
        self.identity = {"stockCode": self.sym, "desc": "主力=超大单+大单，20万元或6万股",
                         "mainNetIn": "999999"}
        self.rows = [{"date": d, "price": "10.00", "mainNetIn": "-50"} for d in self.dates]
        self.tencent = {"code": 0, "data": {"todayFundFlow": self.identity, "insCode": "pt01801055",
                                         "historyFundFlow": {"oneDayKlineList": self.rows}}}
        self.lines = [d+",100,-40,-60,40,60,10,-4,-6,4,6,10,0" for d in self.dates]
        self.east = {"rc": 0, "data": {"code": "002815", "market": 0, "klines": self.lines}}
        self.quote = self.enterContext(patch.object(h.frozen, "actual_quotes", return_value=self.quotes))
        self.get = self.enterContext(patch.object(h.probe, "get"))

    def run_history(self, first=None, second=None, frozen=None, previous=None):
        import intraday_focus_collector as collector
        def response(value):
            return value if isinstance(value, Exception) else (json.dumps(value), self.at)
        self.get.side_effect = [response(self.tencent if first is None else first),
                                response(self.east if second is None else second)]
        return collector.history_result(self.sym, self.dates, self.today, frozen or {}, previous or {})

    def test_one_bound_request_only_and_complete_cache_priority(self):
        self.rows.append({"date": self.today, "price": "11", "mainNetIn": "990"})
        result = self.run_history()
        self.quote.assert_called_once_with("002815", self.dates)
        self.get.assert_called_once()
        self.assertIn("code=sz002815&type=todayFundFlow,historyFundFlow&klineNeedDay=21",
                      self.get.call_args.args[0])
        self.assertNotIn("source_errors", result)
        data = result["data"]
        self.assertEqual((data["provider"], data["coverage"]), ("tencent", "COMPLETE"))
        self.assertEqual([r["date"] for r in data["daily"]], self.dates)
        for n in (1, 5, 10, 20):
            self.assertEqual(data["windows"][str(n)]["net_cny"], -50*n)
        prev = {"trade_date": self.today, "expected_baseline_date": self.dates[-1],
                "stocks": {self.sym: {"historical_fund_flow": result}}}
        self.assertEqual(self.run_history(previous=prev), result)
        locked = h.checked_history(row(dates=self.dates, provider="eastmoney"), self.sym,
                                   self.dates, "FORMAL_FROZEN_ADMISSION")
        self.assertEqual(self.run_history(frozen={self.sym: locked}, previous=prev)["data"], locked)
        self.quote.assert_called_once()
        self.get.assert_called_once()

    def test_wrong_or_missing_security_cannot_be_proved_by_industry_or_matching_prices(self):
        for symbol in (None, "sh002815", "sz000001"):
            with self.subTest(symbol=symbol):
                self.identity["stockCode"] = symbol
                result = self.run_history()
                self.assertEqual(result["source_errors"], {"tencent": "HISTORY_SECURITY_MISMATCH"})
                self.assertEqual(result["data"]["provider"], "eastmoney")
                self.assertEqual(result["data"]["windows"]["20"]["net_cny"], 2000)
        self.identity["stockCode"] = self.sym
        self.tencent["data"]["historyFundFlow"]["stockCode"] = "sz000001"
        self.assertEqual(self.run_history()["source_errors"]["tencent"], "HISTORY_SECURITY_MISMATCH")

    def test_invalid_tencent_data_falls_back_without_reusing_its_rows(self):
        for reason, change in [
                ("HISTORY_DEFINITION_CHANGED", lambda: self.identity.update(desc="changed")),
                ("HISTORY_DATE_ORDER", lambda: self.rows.append(self.rows[-1])),
                ("HISTORY_DATE_ORDER", lambda: self.rows[-1].update(date="2026-11-10")),
                ("HISTORY_DATE_GAP", lambda: self.rows.pop(-2)),
                ("HISTORY_CLOSE_MISMATCH", lambda: self.rows[-1].update(price="10.01")),
                ("NONFINITE_NUMERIC", lambda: self.rows[-1].update(mainNetIn="nan")),
                ("HISTORY_AMOUNT", lambda: self.rows[-1].update(mainNetIn="1001"))]:
            with self.subTest(reason=reason):
                original = json.dumps(self.tencent)
                change()
                result = self.run_history()
                self.assertEqual(result["data"]["provider"], "eastmoney")
                self.assertEqual(result["source_errors"], {"tencent": reason})
                self.tencent = json.loads(original)
                self.rows = self.tencent["data"]["historyFundFlow"]["oneDayKlineList"]
                self.identity = self.tencent["data"]["todayFundFlow"]

    def test_coverage_is_contiguous_and_never_stitched(self):
        self.rows.pop(-6)
        self.assertEqual(self.run_history()["data"]["provider"], "eastmoney")
        self.lines.pop(-6)
        result = self.run_history()
        self.assertEqual(result["data"]["provider"], "tencent")
        self.assertEqual(len(result["data"]["daily"]), 5)
        self.assertEqual(result["data"]["windows"]["10"]["status"], "UNKNOWN")
        self.assertEqual(result["source_errors"], {"tencent": "HISTORY_DATE_GAP", "eastmoney": "HISTORY_DATE_GAP"})
        self.rows.pop()
        self.lines.pop()
        self.assertEqual(self.run_history()["status"], "failed")

    def test_shared_quote_gap_limits_both_sources(self):
        self.quotes.pop(self.dates[-8])
        result = self.run_history()
        self.assertEqual(len(result["data"]["daily"]), 7)
        self.assertEqual(result["source_errors"], {"sina": "HISTORY_QUOTE_COVERAGE"})
        self.get.assert_called_once()

    def test_both_quote_sources_failed_do_not_request_funds(self):
        import subprocess
        backup = self.enterContext(patch.object(h, "_tencent_quotes", side_effect=TimeoutError()))
        self.quotes.pop(self.dates[-1])
        self.assertEqual(self.run_history()["source_errors"], {"sina": "HISTORY_LAST_CLOSE_MISSING", "tencent_newkline": "TimeoutError"})
        self.quote.side_effect = subprocess.TimeoutExpired("private command", 40)
        self.assertEqual(self.run_history()["source_errors"], {"sina": "QUOTE_TIMEOUT", "tencent_newkline": "TimeoutError"})
        self.assertEqual(backup.call_count, 2)
        self.get.assert_not_called()

    def quote_backup(self):
        rows = [[d, "10.00", "10.00", "10.10", "9.90", "100.00", {}, "1.00", "10.00"]
                for d in self.dates]
        return {"code": 0, "data": {self.sym: {"qt": {self.sym: ["51", "股票", self.sym[2:]]},
                                                "day": rows}}}

    def test_tencent_unadjusted_baseline_is_one_series_and_keeps_precision_in_cache(self):
        self.quotes.pop(self.dates[-2])
        backup = self.quote_backup()
        backup["data"][self.sym]["day"].append([self.today, "intraday"])
        result = self.run_history(backup, self.tencent)
        self.assertEqual(result["source_errors"], {"sina": "HISTORY_QUOTE_COVERAGE"})
        self.assertEqual(self.get.call_count, 2)
        self.assertIn("newkline/newkline?param=sz002815,day,,,40,", self.get.call_args_list[0].args[0])
        data = result["data"]
        self.assertEqual(data["quote_source"], "tencent_newkline")
        self.assertEqual(data["amount_resolution_cny"], 100)
        self.assertEqual([r["amount_cny"] for r in data["daily"]], [100000]*20)
        self.assertEqual(data["windows"]["20"]["net_cny"], -1000)
        previous = {"trade_date": self.today, "expected_baseline_date": self.dates[-1],
                    "stocks": {self.sym: {"historical_fund_flow": result}}}
        self.assertEqual(h.cached_history(previous, self.sym, self.dates, self.today), data)

    def test_bad_quote_backup_does_not_request_funds(self):
        self.quote.side_effect = TimeoutError()
        for mode in ("identity", "qfq", "duplicate", "amount_unit", "precision", "gap"):
            response = self.quote_backup()
            block = response["data"][self.sym]
            if mode == "identity": block["qt"][self.sym][2] = "600000"
            if mode == "qfq": block["qfqday"] = block.pop("day")
            if mode == "duplicate": block["day"].append(block["day"][-1])
            if mode == "amount_unit": block["day"][-1][8] = "100000.00"
            if mode == "precision": block["day"][-1][8] = "10"
            if mode == "gap": block["day"].pop(-3)
            with self.subTest(mode=mode):
                self.get.reset_mock()
                result = self.run_history(response)
                self.assertEqual(result["status"], "failed")
                self.get.assert_called_once()
                self.assertIn("tencent_newkline", result["source_errors"])

    def test_both_fail_specific_reasons_and_no_private_text(self):
        import intraday_focus_collector as collector
        error = "HTTP_FAILED:HTTPError:503,HTTPError:503"
        result = self.run_history(ValueError("private payload"), RuntimeError(error))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "ValueError:HISTORY_SOURCE_UNAVAILABLE")
        self.assertEqual(result["source_errors"], {"tencent": "INVALID_VALUE", "eastmoney": error})
        self.assertNotIn("private", json.dumps(result))
        self.quote.assert_called_once()
        summary = collector.summary({"components": {}, "metrics": {}, "historical_fund_flow": result})
        self.assertEqual(summary["historical_fund_flow_errors"], result["source_errors"])
        old = h.checked_history(row(dates=self.dates[-5:]), self.sym, self.dates, "FORMAL_FROZEN_ADMISSION")
        kept = self.run_history(OSError("secret"), RuntimeError(error), frozen={self.sym: old})
        self.assertEqual(kept["data"], old)
        self.assertEqual(kept["source_errors"], {"tencent": "OSError", "eastmoney": error})
        self.assertNotIn("secret", json.dumps(kept))

    def test_eastmoney_still_requires_market_code_and_amount_checks(self):
        for changes, reason in [({"market": 1}, "HISTORY_SECURITY_MISMATCH"),
                                ({"code": "002816"}, "HISTORY_SECURITY_MISMATCH"),
                                ({"klines": [self.dates[0]+",100"]+self.lines[2:]}, "HISTORY_COLUMNS"),
                                ({"klines": [self.lines[0].replace(",100,", ",nan,")]+self.lines[2:]},
                                 "NONFINITE_NUMERIC"),
                                ({"klines": self.lines[:-1]+[self.lines[-1].replace(",10,-4", ",12,-4")]},
                                 "HISTORY_NET_RATIO")]:
            with self.subTest(reason=reason):
                bad = {"rc": 0, "data": {**self.east["data"], **changes}}
                result = self.run_history(TimeoutError(), bad)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["source_errors"]["eastmoney"], reason)


if __name__ == "__main__":
    unittest.main()
