"""No-live-source regression tests for the isolated validation pipeline."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive_signals as signals
from analyze import compile_results, future_result, basket_result


def save(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class ValidationTests(unittest.TestCase):
    def test_archive_requires_complete_close_before_first_write(self):
        day = "2026-12-16"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "archive"
            source = root / "data/research/sector_discovery_audit.json"
            save(source, {"trade_date": day})
            raw_sha = signals.sha_blob(source.read_bytes())
            view = source.with_name("sector_discovery_model_input.jsonl")
            save(view, {"trade_date": day, "source_blob": raw_sha})
            view_sha = signals.sha_blob(view.read_bytes())
            scan = dict(full_market_scan_completed=True, sw3_lifecycle_contract="SW3_V1",
                        active_research_contract="ACTIVE_ONLY_V1", source_latest_blob_sha=view_sha,
                        state_migration_gate=dict(mode="full_close", current_trade_date=day))
            registry = dict(schema_version=2, result_kind="a_share_trend_registry",
                            status="COMPLETE", trade_date=day, generated_at=day, trends=[], scan_audit=scan)
            book = root / "research/trend_registry.json"
            save(book, registry)
            save(book.with_name("trend_handoff.json"), dict(schema_version=1, trade_date=day,
                 result_kind="a_share_trend_handoff", signals=[]))
            path = book.with_name("trend_health.json")
            health = dict(trade_date=day, schema_version="trend_health_v1",
                          status="FORMAL_AUXILIARY_NON_BINDING", latest=[],
                          daily_observations=[dict(trade_date=day, trends=[])])
            with patch.object(signals, "ROOT", root), patch.object(signals, "ARCHIVE_ROOT", archive):
                for bad in (b"\xdf", b"null", b"{}", b'{"latest":'):
                    path.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        signals.archive(day)
                    self.assertFalse(archive.exists())
                save(path, health)
                for bad in (view_sha[:-5], "0" * 40):
                    scan["source_latest_blob_sha"] = bad
                    save(book, registry)
                    with self.assertRaisesRegex(ValueError, "TREND_CLOSE_INPUT_SHA_MISMATCH"):
                        signals.archive(day)
                    self.assertFalse(archive.exists())
                scan["source_latest_blob_sha"] = view_sha
                save(book, registry)
                self.assertEqual(signals.archive(day), "created")
                manifest = archive / day / "manifest.json"
                before = manifest.read_bytes()
                self.assertEqual(json.loads(before)["verified_health_blob_sha"], signals.sha_blob(path.read_bytes()))
                path.unlink()
                self.assertEqual(signals.archive(day), "existing")
                self.assertEqual(manifest.read_bytes(), before)
                view.unlink()
                scan["source_latest_blob_sha"] = raw_sha
                signals.verify_close_input(registry, root)

    def test_future_is_pending_before_horizon_matures(self):
        prices = {"2026-10-13": {"stocks": {"000001": {"close": 10, "history_basis": "qfq"}}}}
        calendar = ["2026-10-13", "2026-10-14"]
        self.assertEqual(future_result("000001", "2026-10-13", 1, prices, calendar,
                                       "2026-10-13")["state"], "pending")

    def test_missing_close_is_not_counted_as_loss(self):
        prices = {
            "2026-10-13": {"stocks": {"000001": {"close": 10, "history_basis": "qfq"}}},
            "2026-10-14": {"stocks": {}, "market_daily_return_pct": -2},
        }
        calendar = list(prices)
        self.assertEqual(future_result("000001", calendar[0], 1, prices, calendar,
                                       calendar[-1])["state"], "data_gap")

    def test_trend_lifecycle_distinguishes_downgrade_from_disappearance(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            start = "2026-10-13"
            next_day = "2026-10-14"
            final = "2026-10-15"
            for day, state in [(start, "趋势确认"),
                               (next_day, "候选趋势"),
                               (final, "观察")]:
                folder = base / "archive" / day
                save(folder / "manifest.json", {"trade_date": day})
                save(folder / "trend_registry.json", {"trade_date": day})
                save(folder / "trend_handoff.json", {"trade_date": day,
                     "signals": [{"trend_name": "板块A"}] if day == start else []})
                save(folder / "universe.json", {"板块A": {
                    "market_state": state, "constituents": ["000001"],
                    "constituents_usable": True, "universe_issues": []}})
                save(base / "prices" / (day + ".json"), {
                    "trade_date": day,
                    "expected_market_calendar": [start, next_day, final],
                    "market_daily_return_pct": 0,
                    "stocks": {"000001": {"close": 10, "history_basis": "qfq"}}
                })
            result = compile_results(base)
            self.assertEqual(result["closed_confirmations"], 1)
            self.assertEqual(result["one_day_confirmations"], 1)
            self.assertEqual(result["closed_recommendations"], 1)
            self.assertEqual(result["one_day_recommendations"], 1)
            events = json.loads((base / "results" / "trends.json").read_text())["items"]
            self.assertEqual(events[0]["first_downgrade_date"], next_day)
            self.assertEqual(events[0]["ending"], "lost_confirmation")

    def industry_events(self, sessions, legacy=None):
        with tempfile.TemporaryDirectory() as d, patch.object(signals, "ROOT", Path(d)):
            base = Path(d)
            dates = [day for day, _, _ in sessions]
            code = "S480201"
            for day, trigger, state in sessions:
                folder = base / "archive" / day
                episode = dict(episode_id=f"{code}#{trigger}", trigger_trade_date=trigger)
                row = dict(industry_code=code, industry_name="国有大型银行Ⅲ", market_state=state,
                           industry_lifecycle={"episodes": [episode]})
                book = dict(schema_version=3, trade_date=day,
                            trends=[dict(trend_name=n, industry_assessments=[row]) for n in ("A", "B")])
                save(folder / "manifest.json", {"trade_date": day})
                save(folder / "trend_registry.json", book)
                routes = [dict(trend_name=n, industry_codes=[code]) for n in ("A", "B")]
                save(folder / "trend_handoff.json", dict(trade_date=day, schema_version=2,
                                                        signals=routes if state == "趋势确认" else []))
                universe = signals.frozen_universe(book, day)
                self.assertEqual(list(universe), [code])
                if legacy and day in legacy:
                    # A shared theme and its basket are not a proxy for an SW3 verdict.
                    book.update(schema_version=2)
                    save(folder / "trend_registry.json", book)
                    route = dict(industry_codes=[code], industry_lifecycles=[
                        dict(industry_code=code, episode_id=episode["episode_id"])])
                    save(folder / "trend_handoff.json", dict(schema_version=1, trade_date=day,
                         signals=[dict(route, trend_name="旧主题")] if legacy[day] else []))
                    universe = {"旧主题": dict(market_state="趋势确认", constituents_usable=True,
                                             constituents=["000001", "000002"])}
                save(folder / "universe.json", universe)
                save(base / "prices" / (day + ".json"), dict(trade_date=day, expected_market_calendar=dates,
                                                           market_daily_return_pct=0, stocks={}))
            result = compile_results(base)
            return result, json.loads((base / "results" / "trends.json").read_text())

    def test_cutover_preserves_runs_without_borrowing_the_theme_basket(self):
        a, b, c, d = ("2026-12-" + day for day in ("25", "28", "29", "30"))
        sessions = [(a, a, "趋势确认"), (b, a, "趋势确认"), (c, a, "趋势确认"), (d, a, "观察")]
        summary, events = self.industry_events(sessions, {a: False, b: True})
        self.assertEqual((summary["one_day_confirmations"], summary["one_day_recommendations"]), (0, 0))
        confirmed, recommended = events["items"][-1], events["recommendations"][-1]
        self.assertEqual((confirmed["continued_from"], confirmed["confirmed_sessions"]), (a, 3))
        self.assertEqual((recommended["continued_from"], recommended["recommended_sessions"]), (b, 2))
        for e in (confirmed, recommended):
            self.assertEqual((e["start_date"], e["frozen_constituent_count"]), (c, 0))
        # A prior confirmation without a handoff does not lengthen a recommendation.
        summary, _ = self.industry_events(sessions, {a: False, b: False})
        self.assertEqual((summary["one_day_confirmations"], summary["one_day_recommendations"]), (0, 1))
        # A downgrade and a new episode each break the run even if the theme stays confirmed.
        for old in [(b, a, "候选趋势"), (b, b, "趋势确认")]:
            summary, _ = self.industry_events([sessions[0], old, *sessions[2:]], {a: True, b: True})
            self.assertEqual((summary["one_day_confirmations"], summary["one_day_recommendations"]), (1, 1))

    def test_industry_archives_deduplicate_routes_and_track_the_same_code(self):
        first = "2026-12-23"
        result, events = self.industry_events([
            (first, first, "趋势确认"),
            ("2026-12-24", first, "观察"),
            ("2026-12-25", first, "趋势确认"),
        ])
        self.assertEqual(result["one_day_confirmations"], 1)
        self.assertEqual(result["one_day_recommendations"], 1)
        for key in ("items", "recommendations"):
            original, restored = events[key]
            self.assertEqual([x["market_state"] for x in original["state_timeline"]],
                             ["趋势确认", "观察", "趋势确认"])
            self.assertEqual(original["episode_id"], restored["episode_id"])

    def test_reentry_after_repair_expiry_has_a_separate_industry_timeline(self):
        first, second = "2026-12-21", "2026-12-25"
        _, events = self.industry_events([
            (first, first, "趋势确认"),
            ("2026-12-22", first, "候选趋势"),
            ("2026-12-23", first, "观察"),
            ("2026-12-24", first, "候选趋势"),
            (second, second, "观察"),
            ("2026-12-28", second, "趋势确认"),
        ])
        for key in ("items", "recommendations"):
            old, new = events[key]
            self.assertEqual([x["date"] for x in old["state_timeline"]],
                             [first, "2026-12-22", "2026-12-23", "2026-12-24"])
            self.assertEqual([x["date"] for x in new["state_timeline"]], ["2026-12-28"])
            self.assertEqual(old["episode_id"], "S480201#" + first)
            self.assertEqual(new["episode_id"], "S480201#" + second)

    def test_adjacent_archives_cannot_extend_counts_across_episode_ids(self):
        first, second = "2026-12-21", "2026-12-23"
        _, events = self.industry_events([
            (first, first, "趋势确认"),
            ("2026-12-22", first, "趋势确认"),
            (second, second, "趋势确认"),
        ])
        self.assertEqual([e["confirmed_sessions"] for e in events["items"]], [2, 1])
        self.assertEqual([e["recommended_sessions"] for e in events["recommendations"]], [2, 1])

    def test_missing_archive_day_right_censors_episode(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            dates = ["2026-10-13", "2026-10-14", "2026-10-15"]
            for day in (dates[0], dates[2]):
                folder = base / "archive" / day
                save(folder / "manifest.json", {"trade_date": day})
                save(folder / "trend_registry.json", {"trade_date": day})
                save(folder / "universe.json", {"板块A": {
                    "market_state": "趋势确认", "constituents": ["000001"],
                    "constituents_usable": True, "universe_issues": []}})
            save(base / "prices" / (dates[-1] + ".json"), {
                "expected_market_calendar": dates, "market_daily_return_pct": 0,
                "stocks": {"000001": {"close": 10, "history_basis": "qfq"}}
            })
            result = compile_results(base)
            self.assertEqual(result["closed_confirmations"], 0)
            self.assertEqual(result["censored_confirmations"], 1)
            self.assertEqual(result["trend_episodes"], 2)

    def test_basket_requires_near_complete_coverage(self):
        days = ["2026-10-13", "2026-10-14"]
        prices = {
            days[0]: {"stocks": {"000001": {"close": 10, "history_basis": "qfq"}}},
            days[1]: {"stocks": {"000001": {"close": 11, "history_basis": "qfq"}},
                      "market_daily_return_pct": 1}
        }
        value = basket_result(["000001", "000002"], days[0], 1, prices, days, days[-1])
        self.assertEqual(value["state"], "data_gap")


if __name__ == "__main__":
    unittest.main()
