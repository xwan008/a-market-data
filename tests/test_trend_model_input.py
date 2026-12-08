import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_trend_model_input import (
    canonical, compact, expected_objective, pack, restore_objective, unpack, write_model_input,
)

ROOT = Path(__file__).resolve().parents[1]


class TrendModelInputTests(unittest.TestCase):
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
