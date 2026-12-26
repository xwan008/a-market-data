"""Offline regression of the pinned completed-session calendar and digest CLI."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from global_digest_source_probe import CN
from global_digest_session_review import session_reference


class MainlandSessions(unittest.TestCase):
    def check_reference(self, cutoff, date, prior):
        for key in CN:
            with self.subTest(key=key, cutoff=cutoff):
                result = session_reference(key, dt.datetime.fromisoformat(cutoff))
                self.assertEqual(result, {
                    "expected_trade_date": date,
                    "prior_trade_date": prior,
                    "session_close_at": date + "T07:00:00+00:00",
                })

    def test_new_year_and_close_buffer(self):
        for cutoff, date, prior in (
            ("2026-12-31T11:40:00+00:00", "2026-12-31", "2026-12-30"),
            ("2026-12-31T23:40:00+00:00", "2026-12-31", "2026-12-30"),
            ("2027-01-03T23:40:00+00:00", "2026-12-31", "2026-12-30"),
            ("2027-01-04T07:14:59+00:00", "2026-12-31", "2026-12-30"),
            ("2027-01-04T07:15:00+00:00", "2027-01-04", "2026-12-31"),
            ("2027-01-04T11:40:00+00:00", "2027-01-04", "2026-12-31"),
        ):
            self.check_reference(cutoff, date, prior)

    def test_official_holiday_ranges_and_reopening(self):
        # Independently encode the official closure ranges and expected prior
        # sessions, rather than deriving test data from the production list.
        cases = (
            ("2027-01-01", "2027-01-03", "2026-12-31", "2026-12-30", "2027-01-04"),
            ("2027-02-05", "2027-02-14", "2027-02-04", "2027-02-03", "2027-02-15"),
            ("2027-04-03", "2027-04-05", "2027-04-02", "2027-04-01", "2027-04-06"),
            ("2027-05-01", "2027-05-05", "2027-04-30", "2027-04-29", "2027-05-06"),
            ("2027-06-09", "2027-06-09", "2027-06-08", "2027-06-07", "2027-06-10"),
            ("2027-09-15", "2027-09-15", "2027-09-14", "2027-09-13", "2027-09-16"),
            ("2027-10-01", "2027-10-07", "2027-09-30", "2027-09-29", "2027-10-08"),
        )
        for start, end, date, prior, reopen in cases:
            day = dt.date.fromisoformat(start)
            while day <= dt.date.fromisoformat(end):
                self.check_reference(day.isoformat() + "T11:40:00+00:00", date, prior)
                day += dt.timedelta(days=1)
            self.check_reference(reopen + "T11:40:00+00:00", reopen, date)
        for closed, date, prior in (
            ("2027-01-31", "2027-01-29", "2027-01-28"),
            ("2027-05-08", "2027-05-07", "2027-05-06"),
            ("2027-09-26", "2027-09-24", "2027-09-23"),
            ("2027-10-09", "2027-10-08", "2027-09-30"),
        ):
            self.check_reference(closed + "T11:40:00+00:00", date, prior)

    def test_unknown_year_and_other_exchange(self):
        self.check_reference("2027-12-31T11:40:00+00:00", "2027-12-31", "2027-12-30")
        for key in CN:
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "CALENDAR_COVERAGE_OUT_OF_RANGE"):
                    session_reference(key, dt.datetime.fromisoformat("2028-01-01T01:00:00+00:00"))
        self.assertEqual(session_reference("sp500", dt.datetime.fromisoformat(
            "2027-01-04T11:40:00+00:00"))["expected_trade_date"], "2026-12-31")

    def run_normalizer(self, cutoff, quote_date, provider):
        # Exercise the real CLI, including its calendar-error-to-null path,
        # but use local synthetic provider fixtures and never fetch/publish.
        row = dict(name=provider, source="fixture", status="PROBE_OK",
                   started_at=cutoff, finished_at=cutoff,
                   data={"candidates": {key: dict(provider_symbol=symbol,
                       provider_name=key, unit="points", price=101, prev_close=100,
                       quote_at=quote_date + "T15:00:00+08:00")
                       for key, symbol in CN.items()}})
        probe = dict(schema_version=3, started_at=cutoff, finished_at=cutoff, results=[row])
        with tempfile.TemporaryDirectory() as folder:
            input_path = Path(folder) / "probe.json"
            output_path = Path(folder) / "snapshot.json"
            input_path.write_text(json.dumps(probe), encoding="utf-8")
            subprocess.run([sys.executable, str(ROOT / "scripts/global_digest_snapshot_research.py"),
                            "--probe", str(input_path), "--output", str(output_path)],
                           check=True, capture_output=True, text=True)
            return json.loads(output_path.read_text(encoding="utf-8"))

    def test_cli_primary_fallback_and_stale_rejection(self):
        for cutoff, date in (
            ("2026-12-31T23:40:00+00:00", "2026-12-31"),
            ("2027-01-03T23:40:00+00:00", "2026-12-31"),
            ("2027-01-04T11:40:00+00:00", "2027-01-04"),
        ):
            for provider in ("cn_tencent_batch", "cn_sina_batch"):
                with self.subTest(cutoff=cutoff, provider=provider):
                    snapshot = self.run_normalizer(cutoff, date, provider)
                    for key in CN:
                        self.assertEqual(snapshot["market_sessions"][key]["expected_trade_date"], date)
                        selected = snapshot["market_candidates"][key]["selected"]
                        self.assertEqual((selected["provider"], selected["trade_date"]), (provider, date))
        for cutoff, date in (
            ("2027-01-04T11:40:00+00:00", "2026-12-31"),  # stale after close
            ("2028-01-01T01:00:00+00:00", "2027-12-31"),  # unknown calendar year
        ):
            snapshot = self.run_normalizer(cutoff, date, "cn_tencent_batch")
            for key in CN:
                self.assertEqual(snapshot["market_candidates"][key]["status"], "MISSING_OR_CONFLICT")
                self.assertIn("EXPECTED_DATE_MISSING_OR_MISMATCH",
                              [e["reason"] for e in snapshot["market_candidates"][key]["errors"]])


if __name__ == "__main__":
    unittest.main()
