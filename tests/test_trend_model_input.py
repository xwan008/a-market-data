import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.build_trend_model_input import (
    canonical, compact, expected_objective, pack, restore_objective, unpack, write_model_input,
)
from scripts.validate_trend_publication_pair import verify_close_input

ROOT = Path(__file__).resolve().parents[1]


class TrendModelInputTests(unittest.TestCase):
    def test_fallback_rebuilds_only_objective_rows_and_binds_the_source_audit(self):
        audit = {"trade_date": "2026-12-29", "industry_count": 1,
                 "discovery_coverage_audit": {"priorities": ["hidden"]},
                 "sectors": [{"id": "industry:S730205", "score": 99, "channels": ["STRONG"],
                              "reason": "hidden", "overlaps_with": ["hidden"],
                              "daily_structure": {"series": [{"trade_date": "2026-12-29", "advancing_count": 7}]}}]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "data/research/sector_discovery_audit.json"
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(audit))
            target = root / "run/sector_discovery_model_input.jsonl"
            output = subprocess.check_output([sys.executable, str(ROOT / "scripts/build_trend_model_input.py"),
                                              "--audit", str(source), "--output", str(target)])
            header, part = map(json.loads, target.read_text().splitlines())
            self.assertEqual(restore_objective(dict(part, metadata=header["metadata"])), expected_objective(audit))
            self.assertNotIn("hidden", target.read_text() + output.decode())
            book = dict(trade_date=audit["trade_date"], scan_audit={"source_latest_blob_sha": header["source_blob"]})
            self.assertEqual(verify_close_input(book, root), audit)

    def test_null_zero_bool_and_heterogeneous_fields(self):
        fixtures = [[], [{"a": None, "b": 0}, {"a": None, "b": False}],
                    [{"a": None}, {"b": 0}]]
        for rows in fixtures:
            self.assertEqual(canonical(unpack(pack(rows))), canonical(rows))

    def test_published_audit_roundtrip_and_phase_isolation(self):
        source = ROOT / "data/research/sector_discovery_audit.json"
        raw = source.read_bytes()
        audit = json.loads(raw)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "view.jsonl"
            header = write_model_input(source, path)
            records = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(records[0], header)
            self.assertEqual(header["source_blob"], hashlib.sha1(
                b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest())
            self.assertEqual(header["part_count"], len(records)-1)
            sectors = []
            observations = 0
            for i, part in enumerate(records[1:], 1):
                self.assertEqual(part["part"], i)
                rows = restore_objective(dict(part, metadata={}))["sectors"]
                self.assertTrue(all(not {"score", "channels", "reason", "overlaps_with"}
                                    & row.keys() for row in rows))
                self.assertLessEqual(len(rows), 25)
                sectors.extend(rows)
                observations += len(unpack(part["daily_observations"]))
            self.assertEqual(canonical(dict(header["metadata"], sectors=sectors)),
                             canonical(expected_objective(audit)))
            self.assertEqual(len(sectors), audit["industry_count"])
            self.assertEqual(observations, header["daily_observation_count"])
            self.assertNotIn("discovery_coverage_audit", header["metadata"])
            self.assertLess(path.stat().st_size, len(raw))
            self.assertEqual(source.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
