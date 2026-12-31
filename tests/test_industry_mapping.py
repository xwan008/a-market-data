"""Weekly SW2021 regression tests. No real market requests or publication."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import refresh_industry_mapping as sw
from enrich_shards_with_industry import enrich_shard_payload

DAY = "2026-12-30"
STAMP = "2026-12-31T12:40:00+08:00"
BANK = ("480301", "银行", "股份制银行Ⅱ", "股份制银行Ⅲ")
OTHER = ("480401", "银行", "城商行Ⅱ", "城商行Ⅲ")
QUOTE = dict(name="样本", price_time=DAY+"T15:00:00+08:00", confidence="high",
             open=1, high=2, low=1, volume=1)


class IndustryRefreshTests(unittest.TestCase):
    def setUp(self):
        self.stocks = {f"{n:06d}": dict(QUOTE) for n in range(1, 101)}
        self.latest = dict(trade_date=DAY, market_status="closed_or_no_trade", stocks=self.stocks)
        self.history = [(c, "20210730", BANK[0], "") for c in self.stocks]
        self.old = dict(schema_version=2, trade_date_reference="2026-09-04",
                        taxonomy="申万行业分类标准2021版", companies={})

    def build(self):
        return sw.build(self.latest, self.old, self.history, [BANK, OTHER], STAMP)

    def test_full_refresh_uses_effective_records_available_by_close(self):
        self.history[:0] = [
            ("1", "2026-12-31", BANK[0], "2026-12-28"),
            ("1", "2026-12-29", OTHER[0], DAY),
            ("1", DAY, BANK[0], "2026-12-31"),
        ]
        index = self.build()
        self.assertEqual((index["trade_date_reference"], index["refresh_days"]), (DAY, 7))
        one = index["companies"]["000001"]
        self.assertEqual((one["industry_code"], one["sw_level2_code"]), ("S480401", "S4804"))
        self.assertEqual(one["classification_change_date"], "2026-12-29")
        self.assertEqual(one["last_verified_at"], STAMP)
        payload, counts = enrich_shard_payload({"stocks": self.stocks}, index["companies"], index)
        self.assertEqual(counts["mapped"], 100)
        self.assertEqual(payload["stocks"]["000001"]["sw_level3_name"], OTHER[3])

    def test_partial_source_preserves_verified_row_and_does_not_guess_new_code(self):
        self.old = self.build()
        self.old["companies"].pop("000002")
        self.old["companies"]["000001"]["last_verified_at"] = "2026-09-06"
        self.history[:2] = [("1", "20261227", "999999", ""), ("2", "20261231", BANK[0], "")]
        before = copy.deepcopy(self.old)
        result = self.build()
        self.assertEqual(result["companies"]["000001"], before["companies"]["000001"])
        self.assertEqual(result["missing_codes"], ["000002"])
        self.assertEqual(result["failed_refresh_count"], 2)
        self.assertEqual(before, self.old)

    def test_newly_trading_code_is_admitted_without_dropping_established_members(self):
        self.stocks["000001"]["volume"] = 0
        self.old = self.build()
        self.assertNotIn("000001", self.old["companies"])
        self.stocks["000001"]["volume"] = 10
        self.stocks["000002"]["volume"] = 0
        self.assertEqual(len(self.build()["companies"]), 100)

    def test_incomplete_source_or_invalid_session_cannot_reset_reference_day(self):
        self.old = self.build()
        self.history = self.history[:80]
        with self.assertRaises(ValueError):
            self.build()
        self.latest["market_status"] = "trading"
        with self.assertRaisesRegex(ValueError, "completed"):
            self.build()

    def test_source_failure_leaves_file_byte_identical(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "index.json"
            original = json.dumps(self.old).encode()
            path.write_bytes(original)
            with patch.object(sw, "read_json", side_effect=[self.latest, self.old]), \
                    patch.object(sw, "download", side_effect=TimeoutError), self.assertRaises(TimeoutError):
                sw.refresh(path)
            self.assertEqual(path.read_bytes(), original)

    def test_only_weekly_refreshes_before_existing_consumers(self):
        workflows = ROOT / ".github/workflows"
        daily = (workflows / "update-data.yml").read_text()
        weekly = (workflows / "update-weekly-research.yml").read_text()
        self.assertNotIn("refresh_industry_mapping.py", daily)
        self.assertLess(weekly.index("refresh_industry_mapping.py"),
                        weekly.index("enrich_shards_with_industry.py"))
        self.assertLess(weekly.index("enrich_shards_with_industry.py"),
                        weekly.index("build_low_risk_working_sets.py"))

    def test_weekly_trigger_isolation(self):
        import os
        import subprocess
        import textwrap
        workflow = (ROOT / ".github/workflows/update-weekly-research.yml").read_text()
        check = textwrap.dedent(workflow.split("python - <<'PY'\n", 1)[1].split("\n          PY", 1)[0])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".github").mkdir()
            output = root / "outputs"
            for event, marker, expected in (("push", "mode=industry_only", "true"),
                                             ("push", "reason=external_scheduler_weekly", "false"),
                                             ("workflow_dispatch", "mode=industry_only", "false"),
                                             ("schedule", "mode=industry_only", "false")):
                (root / ".github/external-trigger-weekly.txt").write_text(marker)
                output.write_text("")
                env = dict(os.environ, TRIGGER_EVENT=event, GITHUB_OUTPUT=str(output))
                subprocess.run([sys.executable, "-c", check], cwd=root, env=env, check=True)
                self.assertIn("industry_only=" + expected, output.read_text())
