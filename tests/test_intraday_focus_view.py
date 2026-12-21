"""Read-only replay of a published snapshot; no network or formal writes."""
import copy
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, "scripts")
import intraday_focus_view as v
import intraday_focus_collector as f


class IntradayViewTest(unittest.TestCase):
    def test_formal_source_only(self):
        for source in ({}, {"schema_version": 3, "mode": "SHADOW", "stocks": {}}):
            with self.assertRaisesRegex(ValueError, "FORMAL_INTRADAY_SOURCE_REQUIRED"):
                v.project(json.dumps(source).encode())

    def test_empty_and_unverified_preserved(self):
        raw = {"schema_version": 3, "result_kind": "a_share_intraday_focus",
               "mode": "FORMAL", "research_only": True, "stocks": {},
               "status": "NO_TARGETS"}
        projected = v.project(json.dumps(raw).encode())
        self.assertEqual(projected["stocks"], {})
        self.assertEqual(projected["status"], "NO_TARGETS")
        raw["stocks"]["sh600000"] = {
            "core_gate": "MINUTE_UNAVAILABLE",
            "components": {"same_time_history": {"status": "failed", "error": "HISTORY_UNAVAILABLE"},
                           "minute": {"status": "ok", "data": {"quality": "LIVE", "points": []}}},
            "metrics": {"volume_units_crosschecked": False, "same_time_volume_ratio": None}}
        projected = v.project(json.dumps(raw).encode())
        row = projected["stocks"]["sh600000"]
        self.assertEqual(row["components"], raw["stocks"]["sh600000"]["components"])
        self.assertEqual(row["core_gate"], "MINUTE_UNAVAILABLE")
        self.assertIsNone(row["vwap_by_minute"])

    def test_same_time_sample_quality(self):
        points = [{"time": "0937", "volume_raw": 10}] * 239 + [{"time": "1500", "volume_raw": 1000}]
        cs = {"minute": {"data": {"points": [{"time": "0937"}]}},
              "daily": {"data": {"bars": [{"date": "a", "volume_raw": 1000},
                                          {"date": "b", "volume_raw": 100},
                                          {"date": "c", "volume_raw": 1000}]}},
              "same_time_history": {"data": {"sessions": [
                  {"date": "a", "points": points}, {"date": "b", "points": points},
                  {"date": "c", "points": points[1:]}, {"date": "d", "points": []}]}}}
        summaries, samples = v.same_time_samples(cs)
        self.assertEqual(samples, [10])
        self.assertEqual([x["comparable_sample"] for x in summaries], [True, False, False, False])
        self.assertEqual(summaries[0]["matched_minute_point"], points[0])

    def test_vwap_gated_and_missing_points_not_invented(self):
        row = {"core_gate": "CORE_VALID", "metrics": {"volume_units_crosschecked": True},
               "components": {"minute": {"data": {"quality": "LIVE", "points": [
                   {"time": "0931", "cumulative_volume_raw": 10, "cumulative_amount_raw": 10000},
                   {"time": "0933", "cumulative_volume_raw": 0, "cumulative_amount_raw": 0}]}}}}
        self.assertEqual(v.vwap_points(row), [["0931", 10.0], ["0933", None]])
        row["metrics"]["volume_units_crosschecked"] = False
        self.assertIsNone(v.vwap_points(row))

    @unittest.skipUnless(os.environ.get("INTRADAY_VIEW_FIXTURE"), "requires pinned snapshot fixture supplied by continuity CI")
    def test_exact_published_snapshot_and_cli(self):
        fixture = Path(os.environ["INTRADAY_VIEW_FIXTURE"])
        raw = fixture.read_bytes()
        self.assertEqual(v.blob(raw), "3084d70061584a04b35efe3a6aa0ec8a9c14e41b")
        original = json.loads(raw)
        before = copy.deepcopy(original)
        view = v.project(raw)
        self.assertEqual(view["source_snapshot_blob_sha"], v.blob(raw))
        self.assertEqual(view["view_kind"], v.VIEW_KIND)
        self.assertEqual(view["source_snapshot_path"], v.SOURCE_PATH)
        self.assertEqual(len(view["stocks"]), 3)
        for key, value in original.items():
            if key != "stocks":
                self.assertEqual(view[key], value)
        for sym, source in original["stocks"].items():
            row = view["stocks"][sym]
            for key, value in source.items():
                if key != "components":
                    self.assertEqual(row[key], value)
            for key, value in source["components"].items():
                if key != "same_time_history":
                    self.assertEqual(row["components"][key], value)
            history = row["components"]["same_time_history"]["data"]
            self.assertNotIn("sessions", history)
            self.assertTrue(history["raw_points_omitted"])
            samples = [x["matched_minute_point"]["volume_raw"] for x in history["session_summaries"]
                       if x["comparable_sample"]]
            self.assertEqual(len(samples), source["metrics"]["same_time_sample_count"])
            live = source["components"]["minute"]["data"]["points"]
            self.assertAlmostEqual(live[-1]["cumulative_volume_raw"] / statistics.median(samples),
                                   source["metrics"]["same_time_volume_ratio"])
            self.assertEqual(f.metrics(source["components"]), source["metrics"])
            self.assertEqual(row["vwap_by_minute"], [[p["time"],
                p["cumulative_amount_raw"] / (100 * p["cumulative_volume_raw"])
                if p["cumulative_volume_raw"] > 0 else None] for p in live])
            self.assertAlmostEqual(row["vwap_by_minute"][-1][1], source["metrics"]["vwap_candidate"])
        self.assertEqual(original, before)
        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / "view.json"
            subprocess.run([sys.executable, "scripts/intraday_focus_view.py", "--snapshot",
                            str(fixture), "--output", str(output)], check=True)
            self.assertEqual(json.loads(output.read_bytes()), view)
            self.assertEqual(fixture.read_bytes(), raw)
            self.assertLess(output.stat().st_size, len(raw) * .5)
            print("INTRADAY_VIEW_REPLAY_OK", len(raw), output.stat().st_size,
                  len(view["stocks"]), original["run_id"])

    def test_collector_snapshot_contract(self):
        import ast
        tree = ast.parse(Path(f.__file__).read_text())
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        result = next(n.value for n in ast.walk(main) if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "result" for t in n.targets)
                      and isinstance(n.value, ast.Dict))
        self.assertEqual({k.value for k in result.keys}, {
            "schema_version", "result_kind", "mode", "slot", "expected_baseline_date",
            "run_id", "started_at", "finished_at", "trade_date", "baseline",
            "holdings_source_status", "stocks", "market_indexes", "market_breadth",
            "market_activity_candidate", "board_source_status", "board_coverage", "board_breadth",
            "flow_anchor_status", "flow_anchor_valid_count", "flow_tencent_bounded_anchor_count",
            "board_source_error", "related_boards", "status", "live_core_valid_count",
            "crossday_archive_status", "publication_prepared_at", "research_only",
        })

    @unittest.skipUnless(os.environ.get("INTRADAY_CURRENT_FIXTURE"), "requires pinned published fixture")
    def test_published_snapshot_projection_and_archive_are_read_only(self):
        import intraday_focus_history as history
        raw = Path(os.environ["INTRADAY_CURRENT_FIXTURE"]).read_bytes()
        archive_raw = Path(os.environ["INTRADAY_ARCHIVE_FIXTURE"]).read_bytes()
        original = json.loads(raw)
        view = v.project(raw)
        self.assertEqual(view["source_snapshot_blob_sha"], v.blob(raw))
        for key in ("trade_date", "slot", "run_id", "baseline", "related_boards", "market_indexes"):
            self.assertEqual(view[key], original[key])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "research").mkdir()
            target = root / "research/intraday_focus_snapshot.json"
            archive_path = root / "research/intraday_crossday_archive.json"
            archive_path.write_bytes(archive_raw)
            target.write_bytes(raw)
            previous = history.previous_snapshot(root, original["trade_date"])
            self.assertEqual(previous, original)
            history.archive_context(root, previous, "2026-12-14", original["stocks"])
            self.assertEqual(target.read_bytes(), raw)
            self.assertEqual(archive_path.read_bytes(), archive_raw)
        print("INTRADAY_PUBLICATION_REPLAY_PASS", len(original["stocks"]))


if __name__ == "__main__":
    unittest.main()
