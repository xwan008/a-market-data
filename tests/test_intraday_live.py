"""No network, secrets or writes to the repository."""
from contextlib import redirect_stdout
import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import intraday_live as live
from intraday_live import collector as c, market as p

SYM = "sh600519"
T = dt.datetime(2026, 12, 18, 9, 37, 10, tzinfo=p.TZ)


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.now = T
        self.events = []
        self.prices = {37: 10, 44: 10}
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        days = tuple(T.date() + dt.timedelta(days=i) for i in range(-45, 4)
                     if (T.date() + dt.timedelta(days=i)).weekday() < 5)
        self.days = days
        self.enterContext(patch.object(p, "now", side_effect=lambda: self.now))
        self.enterContext(patch.object(c, "exchange_sessions", return_value=days))
        self.enterContext(patch.object(p, "get", side_effect=self.source))
        self.enterContext(patch.object(c, "locked_flow", side_effect=ValueError("UNAVAILABLE")))
        self.enterContext(patch.object(c.tencent_fund, "fetch", side_effect=ValueError("UNAVAILABLE")))
        self.enterContext(patch.object(c.history, "resolve_history", return_value={}))
        self.enterContext(patch.object(c.context_quality, "market_activity", return_value={}))
        self.enterContext(patch.object(c, "resolve_board_context", return_value={}))
        self.positions = self.enterContext(patch.object(c, "holdings", return_value={"symbols": [], "complete": True}))

    def source(self, url, *args, **kwargs):
        # Keep the actual quote / daily / minute parsers, selection and gate logic.
        minute = self.now.minute
        price = self.prices.get(minute, 10)
        if url.endswith("q=" + SYM):
            self.events.append(("quote", minute))
            if price is None:
                raise RuntimeError("unavailable")
            fields = ["0"] * 52
            fields[1:6] = ["sample", SYM[2:], str(price), "10", "10"]
            fields[30] = self.now.strftime("%Y%m%d%H%M%S")
            fields[33:39] = ["11", "9", "", str(10*(minute-29)), str(minute-29), "1"]
            return 'v_' + SYM + '="' + '~'.join(fields) + '";', self.now
        if "/minute/query" in url:
            self.events.append(("minute", minute))
            lines = [f"09{i} {self.prices.get(i, 10)} {(i-29)*10} {(i-29)*10000}"
                     for i in range(30, minute+1)]
            payload = {"data": {SYM: {"data": {"date": "20261218", "data": lines}}}}
            return json.dumps(payload), self.now
        if "/fqkline/" in url:
            days = [d for d in self.days if d < self.now.date()][-30:]
            bars = [[d.isoformat(), 10, 10, 11, 9, 9000] for d in days]
            return json.dumps({"data": {SYM: {"qfqday": bars}}}), self.now
        raise RuntimeError("unavailable")

    def assess(self, data):
        self.events.append("analysis")
        self.assertFalse((self.tmp / (data["round_id"] + ".json")).exists())
        self.assertEqual(data["observations"][SYM]["quote"]["price"], 10)
        self.now += dt.timedelta(minutes=7)
        return {"round_id": data["round_id"], "checks": {SYM: {"price": [9.75, 10.25]}},
                "draft": "NEVER_ARCHIVE_THIS"}

    def execute(self, assess=None):
        return live.run(assess or self.assess, ["600519", "600519"], self.tmp)

    def breadth_sample(self, at=T):
        lines = []
        counts = {"sh000001": "1773,415,59", "sz399001": "2532,346,62", "bj899050": "342,13,5"}
        for sym, name in c.BREADTH_MARKETS.items():
            fields = [name, "10", "10", "11", "11", "10", "0", "0", "100", "1000"] + ["0"] * 20
            fields.extend(at.strftime("%Y-%m-%d %H:%M:%S").split())
            lines.append(f'var hq_str_{sym}="{",".join(fields)}";')
            lines.append(f'var hq_str_{sym}_zdp="{counts[sym]}";')
        return "\n".join(lines)

    def test_sina_breadth_both_reads_no_east_or_invented_timestamp(self):
        requests = []
        def provider(url, *args, **kwargs):
            if "_zdp" in url:
                requests.append(url)
                return self.breadth_sample(self.now).replace("bj899050_zdp", "missing"), self.now
            return self.source(url, *args, **kwargs)

        with patch.object(p, "get", side_effect=provider), patch.object(c, "east_request") as east:
            result = self.execute()
        east.assert_not_called()
        self.assertEqual(len(requests), 2)
        for url in requests:
            self.assertIn("sh000001_zdp,sz399001_zdp,bj899050_zdp", url)
        data = result["market_breadth"]["data"]
        self.assertEqual(data["source"], "sina")
        self.assertEqual(data["sh_sz"], dict(up=4305, down=761, flat=121, up_ratio=4305/5187))
        self.assertEqual(len(data["rows"]), 2)
        for row in data["rows"]:
            self.assertEqual(row["quality"], "INDEX_TIME_ONLY")
            self.assertIsNone(row["quote_at"])
            self.assertEqual(row["index_quote_at"], self.now.isoformat())
        self.assertEqual(result["market_activity_candidate"]["status"], "ok")

    def test_breadth_fallback_replaces_whole_source(self):
        valid = self.breadth_sample()
        raw = {"diff": [dict(f12=sym[2:], f14=name, f104=100, f105=90, f106=10, f124=int(T.timestamp()))
                        for sym, name in c.BREADTH_MARKETS.items()]}
        for sample in (self.breadth_sample(T-dt.timedelta(seconds=61)),
                       valid.replace("2532,346,62", "0,0,0"), valid.replace("1773,415,59", "1,-2,3"),
                       valid.replace("sh000001_zdp", "missing"), valid+valid):
            with self.subTest(sample=sample[-45:]), patch.object(p, "get", return_value=(sample, T)), \
                    patch.object(c, "east_request", return_value=(raw,T)) as east:
                data = c.market_breadth()
                east.assert_called_once()
                self.assertEqual(data["source"], "eastmoney")
                self.assertTrue(data["fallback_reason"])
                self.assertEqual(data["sh_sz"]["up"], 200)
                self.assertEqual(len(data["rows"]), 3)

    def test_failed_recheck_drops_old_counts_but_keeps_stock_review(self):
        def provider(url, *args, **kwargs):
            if "_zdp" in url and self.now == T:
                return self.breadth_sample(), T
            return self.source(url, *args, **kwargs)

        def assess(data):
            breadth = data["evidence"]["market_breadth"]["data"]
            self.assertEqual(len(breadth["rows"]), 3)
            self.assertEqual(breadth["sh_sz"]["up"], 4305)
            return self.assess(data)

        with patch.object(p, "get", side_effect=provider):
            result = self.execute(assess)
        self.assertEqual(result["market_breadth"]["status"], "failed")
        self.assertNotIn("data", result["market_breadth"])
        self.assertEqual(result["reviews"][SYM]["status"], "CHECKS_STABLE")

    def test_no_partial_or_stale_breadth_after_sina_error(self):
        rows = [dict(f12=sym[2:], f14=name, f104=100, f105=90, f106=10, f124=int(T.timestamp()))
                for sym, name in c.BREADTH_MARKETS.items()]
        for group in (rows[:1], rows+rows[:1], [rows[0], dict(rows[1], f124=int(T.timestamp())-80)]):
            with patch.object(p, "get", side_effect=RuntimeError("HTTP_FAILED:HTTPError:502")), \
                    patch.object(c, "east_request", return_value=({"diff":group}, T)):
                result = c.wrapped(c.market_breadth)
                self.assertEqual(result["status"], "failed")
                self.assertIn("502", result["error"])
                self.assertIn("eastmoney", result["error"])

    def test_real_parsers_two_reads_then_one_private_archive(self):
        result = self.execute()
        self.assertEqual(self.events, [("quote", 37), ("minute", 37), "analysis",
                                       ("quote", 44), ("minute", 44)])
        self.assertEqual(result["reviews"][SYM]["status"], "CHECKS_STABLE")
        self.assertEqual(result["reviews"][SYM]["entry_price_status"], "NO_PLAN")
        self.assertEqual(result["reviews"][SYM]["latest"]["quote"]["quote_at"], self.now.isoformat())
        self.positions.assert_not_called()
        path, = self.tmp.glob("*.json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        raw = path.read_text()
        self.assertNotIn("NEVER_ARCHIVE_THIS", raw)
        self.assertNotIn('"checks"', raw)
        record = json.loads(raw)
        self.assertEqual(record["mode"], "RESEARCH_ONLY")
        self.assertLess(record["before"]["finished_at"], record["after"]["finished_at"])

    def entry_draft(self, data):
        draft = self.assess(data)
        draft["checks"][SYM] = {"entry": {"low": 9.75, "high": 10.25, "max_price": 10.4}}
        return draft

    def test_entry_frozen_before_second_fetch_even_if_draft_mutates(self):
        shared = {}
        self.prices[44] = 10.6

        def assess(data):
            shared.update(self.entry_draft(data))
            return shared

        def fetch(*args, **kwargs):
            if shared:
                shared["checks"][SYM]["entry"].update(low=10.5, high=11, max_price=11)
                shared["checks"][SYM]["price"] = [11]
            return self.source(*args, **kwargs)

        with patch.object(p, "get", side_effect=fetch):
            result = self.execute(assess)
        review = result["reviews"][SYM]
        self.assertEqual(shared["checks"][SYM]["entry"]["high"], 11)
        self.assertEqual(review["frozen_entry"], {"low": 9.75, "high": 10.25, "max_price": 10.4})
        self.assertEqual(review["entry_price_status"], "ABOVE_CAP")
        self.assertEqual(review["status"], "REASSESS")
        self.assertNotIn("max_price", next(self.tmp.glob("*.json")).read_text())

    def test_price_cap_never_extends_range_or_raises_lower_bound(self):
        plan = live.Entry(9.75, 10.25, 10.4)
        for price, status in [(9.7, "BELOW_RANGE"), (9.75, "IN_RANGE"), (10.25, "IN_RANGE"),
                              (10.3, "ABOVE_RANGE"), (10.4, "ABOVE_RANGE"), (10.41, "ABOVE_CAP")]:
            self.assertEqual(plan.classify(price), status)
        self.assertEqual(live.Entry(9.75, 10.25, 10.1).classify(10.2), "ABOVE_CAP")

    def test_no_price_chasing_when_both_prices_above_range(self):
        def assess(data):
            draft = self.entry_draft(data)
            draft["checks"][SYM]["entry"].update(low=9.2, high=9.8)
            return draft
        r = self.execute(assess)["reviews"][SYM]
        self.assertEqual(r["status"], "CHECKS_STABLE")
        self.assertEqual(r["entry_price_status"], "ABOVE_RANGE")

    def test_invalid_entry_is_not_sorted_or_inferred(self):
        def assess(data):
            draft = self.entry_draft(data)
            draft["checks"][SYM]["entry"]["high"] = 9.5
            return draft
        r = self.execute(assess)["reviews"][SYM]
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertIn("INVALID_ENTRY", r["reasons"])
        self.assertNotIn("frozen_entry", r)

    def test_entry_survives_failed_refresh_without_price_confirmation(self):
        self.prices[44] = None
        r = self.execute(self.entry_draft)["reviews"][SYM]
        self.assertEqual(r["entry_price_status"], "UNVERIFIED")
        self.assertEqual(r["frozen_entry"]["low"], 9.75)

    def test_recovery_does_not_clear_review_requirement(self):
        self.prices[41] = 9.7
        r = self.execute(self.entry_draft)["reviews"][SYM]
        self.assertEqual(r["entry_price_status"], "IN_RANGE")
        self.assertEqual(r["status"], "REASSESS")

    def test_cross_and_recover(self):
        self.prices[41] = 9.7
        review = self.execute()["reviews"][SYM]
        self.assertEqual(review["status"], "REASSESS")
        self.assertIn("updated_evidence", review)

    def test_touch_or_leave_range(self):
        self.prices[44] = 10.25
        self.assertEqual(self.execute()["reviews"][SYM]["status"], "REASSESS")

    def test_no_rescue_and_no_analysis_on_failed_first_read(self):
        self.prices[37] = None
        self.assertEqual(self.execute()["status"], "BLOCKED_ORIGINAL")
        self.assertNotIn("analysis", self.events)

    def test_no_old_price_on_failed_second_read(self):
        self.prices[44] = None
        r = self.execute()["reviews"][SYM]
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertNotIn("quote", r["latest"])

    def test_mandatory_condition_missing(self):
        def assess(data):
            draft = self.assess(data)
            draft["checks"][SYM]["flow5"] = [0]
            return draft
        self.assertEqual(self.execute(assess)["reviews"][SYM]["status"], "UNVERIFIED")

    def test_invalid_draft_never_refreshes(self):
        with self.assertRaisesRegex(ValueError, "UNMATCHED_DRAFT"):
            self.execute(lambda data: {"round_id": "another", "checks": {}})
        self.assertEqual(self.events.count(("quote", 37)), 1)

    def test_session_change_blocks_review(self):
        def assess(data):
            draft = self.assess(data)
            self.now = self.now.replace(hour=13)
            return draft
        with self.assertRaisesRegex(ValueError, "SESSION_CHANGED"):
            self.execute(assess)

    def test_weekend_stops_before_requests(self):
        self.now += dt.timedelta(days=1)
        with self.assertRaisesRegex(ValueError, "OUTSIDE_MARKET_SESSION"):
            self.execute()
        self.assertFalse(self.events)

    def test_bad_time_and_unadvanced_quote(self):
        q = {"quality": "LIVE", "quote_at": T.isoformat(), "received_at": T.isoformat(), "prev_close": 10, "source": "tencent"}
        self.assertFalse(live.fresh(q, T+dt.timedelta(seconds=61)))
        self.assertFalse(live.fresh(q, T-dt.timedelta(seconds=1)))
        self.assertFalse(live.fresh({**q, "quote_at": "09:37:00"}, T))
        self.assertEqual(live.compare({"quote": q}, {"quote": q}, {}, [])[0], "UNVERIFIED")

    def test_board_change_and_uncomparable_source(self):
        def sample(at, code, pct):
            return {"quote": {"quote_at": at.isoformat(), "prev_close": 10, "source": "tencent"},
                    "minute_at": at.isoformat(),
                    "signals": {"board_pct": {"source": code, "value": pct, "at": at.isoformat()}}}
        first = sample(T, "abc", 1)
        for code, want in [("abc","REASSESS"), ("xyz","UNVERIFIED")]:
            second = sample(T+dt.timedelta(minutes=2), code, -1)
            self.assertEqual(live.compare(first, second, {"board_pct": [0]}, [])[0], want)

    def test_sw2_rank_is_auxiliary_for_both_live_reads(self):
        calls = []
        def provider(url, *args, **kwargs):
            if "/rank/pt/getRank?" not in url:
                return self.source(url, *args, **kwargs)
            calls.append(url)
            row = dict(code="pt01801083", stock_type="BK-HY-2", name="元件", zxj="101",
                       volume=str(self.now.minute * 100), zgb="55/61" if len(calls)==1 else "0/61")
            return json.dumps({"code": 0, "data": {"rank_list": [row]}}), self.now

        def boards(*args):
            quote = dict(board_code="801083", name="元件", quality="LIVE", sw_level=2,
                         quote_at=self.now.isoformat(), received_at=self.now.isoformat(),
                         price=101, volume=self.now.minute * 100, change_pct_candidate=1)
            return {"coverage": {"sw2_requested": 1}, "related": {SYM: {"status": "ok", "data": quote}}}

        def assess(req):
            item = req["evidence"]["board_breadth"]["boards"]["801083"]
            self.assertEqual(item["up_ratio"], 55/61)
            self.assertEqual(item["timing"], "INDEX_MATCH_ONLY")
            self.assertNotIn("up_ratio", req["observations"][SYM]["signals"])
            return self.assess(req)

        with patch.object(p, "get", side_effect=provider), patch.object(c, "resolve_board_context", side_effect=boards):
            result = self.execute(assess)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all("board_type=hy2" in url and SYM not in url for url in calls))
        evidence = result["board_breadth"]
        self.assertEqual(evidence["status"], "ok")
        self.assertIsNone(evidence["quote_at"])
        updated = evidence["boards"]["801083"]
        self.assertEqual(updated["up_ratio"], 0)
        self.assertTrue(updated["index_advanced"] and updated["count_changed"])
        self.assertEqual(updated["refresh"], "VOLUME_ADVANCED")
        self.assertTrue(updated["comparable"])
        self.assertEqual(result["reviews"][SYM]["status"], "CHECKS_STABLE")

    def test_rank_clock_and_volume_are_not_counts_timestamps(self):
        def sample(offset, volume, total=61):
            at = (T+dt.timedelta(seconds=offset)).isoformat()
            return {"received_at": at, "boards": {"801083": dict(name="元件", up=55, total=total,
                    index_quote_at=at, index_match=False, rank_volume=volume)}}
        initial = sample(0, 100)
        live.review_board_breadth(initial, None, T)
        for volume, total, want in [(110,61,"VOLUME_ADVANCED"), (100,61,"NO_VOLUME_ADVANCE"),
                                    (99,61,"VOLUME_REGRESSED"), (110,62,"NOT_COMPARABLE")]:
            current = sample(20, volume, total)
            live.review_board_breadth(current, initial, T+dt.timedelta(seconds=21))
            item = current["boards"]["801083"]
            self.assertEqual(item["refresh"], want)
            self.assertEqual(item["comparable"], want=="VOLUME_ADVANCED")
            self.assertEqual(item["timing"], "UNCONFIRMED")
            self.assertFalse(item.get("count_changed"))
        live.review_board_breadth(initial, None, T+dt.timedelta(seconds=61))
        self.assertEqual(initial["boards"]["801083"]["timing"], "STALE_REFERENCE")

    def test_roster_union_and_no_personal_data_in_archive(self):
        self.positions.return_value = {"symbols": [SYM], "complete": True, "extra": "PRIVATE_FIELD"}
        with patch.object(c, "baseline", return_value={"symbols": [SYM]}) as upstream:
            def assess(request):
                self.assertEqual(request["confirmed_holdings"], [SYM])
                return self.assess(request)
            result = live.run(assess, archive=self.tmp)
        upstream.assert_called_once_with("2026-12-17")
        self.positions.assert_called_once()
        self.assertEqual(list(result["reviews"]), [SYM])
        self.assertEqual(len(self.events), 5)
        raw = next(self.tmp.glob("*.json")).read_text()
        self.assertNotIn("PRIVATE_FIELD", raw)
        self.assertNotIn("confirmed_holdings", raw)

    def test_no_promotion_of_blocked_symbol_or_unspecified_check(self):
        self.assertEqual(live.compare({"blocked": "MINUTE_UNAVAILABLE"}, {}, {}, [])[0], "BLOCKED_ORIGINAL")
        self.assertEqual(self.execute(lambda req: {**self.assess(req), "checks": {}})["reviews"][SYM]["status"],
                         "UNVERIFIED")

    def test_conditions_can_change_even_with_missing_flow(self):
        self.prices[44] = 10.4
        def assess(req):
            draft = self.assess(req)
            draft["checks"][SYM]["flow5"] = [0]
            return draft
        review = self.execute(assess)["reviews"][SYM]
        self.assertEqual(review["status"], "UNVERIFIED")
        self.assertEqual(review["reasons"], ["unverified:flow5", "changed:price"])
        self.assertIn("updated_evidence", review)

    def test_jsonl_protocol_and_read_only_evidence(self):
        def assess(req):
            draft = self.assess(req)
            req["observations"][SYM]["quote"]["source"] = "invalid"
            self.assertIn("columns", req["evidence"]["stocks"][SYM]["components"]["minute"]["data"]["points"])
            with patch.object(sys, "stdin", io.StringIO(json.dumps(draft)+"\n")), redirect_stdout(io.StringIO()) as out:
                reply = live.exchange(req)
            self.assertEqual(json.loads(out.getvalue())["round_id"], reply["round_id"])
            return reply
        self.assertEqual(self.execute(assess)["reviews"][SYM]["status"], "CHECKS_STABLE")

    def test_no_read_from_prior_records(self):
        opened = []
        real_open = Path.open
        def observe_open(path, *args, **kwargs):
            opened.append(path)
            return real_open(path, *args, **kwargs)
        with patch.object(Path, "open", observe_open):
            self.execute()
        self.assertEqual([p.name for p in opened if p.name.startswith("intraday_")],
                         ["intraday_suspension_evidence.json"] * 2)
        self.assertFalse([p for p in opened if self.tmp in p.parents])

    def test_calendar_failure_precedes_roster_or_quotes(self):
        with patch.object(c, "exchange_sessions", side_effect=ValueError("EXCHANGE_CALENDAR_UNAVAILABLE")):
            with self.assertRaisesRegex(ValueError, "EXCHANGE_CALENDAR_UNAVAILABLE"):
                live.run(self.assess, archive=self.tmp)
        self.positions.assert_not_called()
        self.assertFalse(self.events)

    def test_late_start_keeps_planned_slot_for_both_reads(self):
        self.now += dt.timedelta(minutes=1)
        slot = T.replace(second=0)
        with patch.object(c, "gather", wraps=c.gather) as reads:
            result = live.run(self.assess, ["600519"], self.tmp, planned_slot=slot)
        self.assertEqual([x.args[1] for x in reads.call_args_list], [slot, slot])
        self.assertEqual(result["before_timing"]["started_at"], (T+dt.timedelta(minutes=1)).isoformat())
        self.assertEqual(result["after_timing"]["finished_at"], self.now.isoformat())

    def test_no_early_or_cross_session_sampling(self):
        for slot in (T+dt.timedelta(minutes=1), T.replace(hour=13)):
            with self.assertRaisesRegex(ValueError, "SLOT_MISMATCH"):
                live.run(self.assess, archive=self.tmp, planned_slot=slot)
        self.positions.assert_not_called()
        self.assertFalse(self.events)

    def test_failed_baseline_keeps_only_confirmed_positions_for_both_requests(self):
        self.positions.return_value = {"symbols": [SYM], "complete": True}
        def assess(request):
            self.assertEqual(request["baseline_status"], "failed")
            self.assertEqual(request["confirmed_holdings"], [SYM])
            self.assertEqual(list(request["observations"]), [SYM])
            return self.assess(request)
        with patch.object(c, "baseline", side_effect=ValueError("BASELINE_SECTOR_DATE")) as roster:
            result = live.run(assess, archive=self.tmp)
        self.assertIn("BASELINE_SECTOR_DATE", result["baseline_error"])
        self.assertEqual(result["reviews"][SYM]["status"], "CHECKS_STABLE")
        self.assertEqual(self.events, [("quote", 37), ("minute", 37), "analysis",
                                       ("quote", 44), ("minute", 44)])
        roster.assert_called_once()
        self.positions.assert_called_once()

    def test_fixed_roster_fresh_round_ignores_existing_archive_and_freezes_once(self):
        previous = self.tmp / "prior.json"
        previous.write_text('{"price":99}')
        self.prices[44] = 10.3
        with patch.object(c, "baseline", return_value={"symbols": [SYM]}) as roster:
            result = live.run(self.entry_draft, archive=self.tmp)
        review = result["reviews"][SYM]
        self.assertEqual(review["frozen_entry"]["high"], 10.25)
        self.assertEqual(review["entry_price_status"], "ABOVE_RANGE")
        self.assertEqual(review["latest"]["quote"]["price"], 10.3)
        self.assertEqual(review["status"], "REASSESS")
        self.assertLessEqual(result["before_timing"]["finished_at"], result["frozen_at"])
        self.assertLessEqual(result["frozen_at"], result["after_timing"]["started_at"])
        self.assertEqual(previous.read_text(), '{"price":99}')
        self.assertTrue((self.tmp / (result["round_id"] + ".json")).exists())
        roster.assert_called_once()
        self.positions.assert_called_once()

    def test_empty_roster_requires_both_sources(self):
        with patch.object(c, "baseline", return_value={"symbols": []}):
            self.assertEqual(live.run(self.assess)["status"], "NO_TARGETS")
            self.positions.side_effect = ValueError("PORTFOLIO_SCHEMA")
            self.assertEqual(live.run(self.assess)["status"], "NO_CONFIRMED_TARGETS")
        self.assertFalse(self.events)


if __name__ == "__main__":
    unittest.main()
