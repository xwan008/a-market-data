"""Regression tests for optional Python evidence publishing and readback guards."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.auxiliary_evidence import audit_industries, check_daily, valid_shortlist
from test_theme_evidence import build_sectors, report, sample_data

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/update-data.yml"


def embedded_python():
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    blocks = []
    for idx, line in enumerate(lines):
        if line.strip() != "python - <<'PY'":
            continue
        indent = len(line) - len(line.lstrip())
        code_lines = []
        for raw in lines[idx + 1:]:
            if raw.strip() == "PY" and len(raw) - len(raw.lstrip()) == indent:
                break
            code_lines.append(raw[indent:] if raw.startswith(" " * indent) else raw)
        else:
            raise AssertionError("unterminated Python heredoc")
        blocks.append("\n".join(code_lines))
    return blocks


class DailyEvidenceWorkflowTests(unittest.TestCase):
    def test_every_embedded_python_block_compiles(self):
        blocks = embedded_python()
        self.assertGreaterEqual(len(blocks), 5)
        for index, block in enumerate(blocks):
            with self.subTest(index=index):
                compile(block, f"daily-workflow-{index}.py", "exec")

    def test_momentum_and_git_readback_guards_present(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("MOMENTUM_SHARDS_VERIFIED", workflow)
        self.assertIn("DAILY_DATA_AND_AUXILIARY_READBACK_OK", workflow)
        self.assertIn("git add -A data", workflow)
        self.assertIn("git fetch origin main --quiet", workflow)
        self.assertNotIn("run: python scripts/build_full_market_price_structure.py", workflow)
        self.assertLess(workflow.index("python scripts/build_bridge.py"),
                        workflow.index("MOMENTUM_SHARDS_VERIFIED"))
        self.assertLess(workflow.index("rm -f data/research/sector_discovery_snapshot.json"),
                        workflow.index("python scripts/build_sector_discovery.py"))

    def test_concurrent_research_commits_cannot_erase_or_block_valid_market_data(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("for attempt in 1 2 3; do", workflow)
        self.assertIn("git rebase origin/main", workflow)
        self.assertIn("DATA_PUBLICATION_RETRY_EXHAUSTED", workflow)
        self.assertIn("git merge-base --is-ancestor HEAD origin/main", workflow)
        self.assertNotIn("git push --force", workflow)


class AuxiliaryDeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data/research"
        self.data.mkdir(parents=True)
        self.sector = self.data / "sector_discovery_snapshot.json"
        self.audit = self.data / "sector_discovery_audit.json"
        self.theme = self.data / "theme_evidence_snapshot.json"
        self.members = self.data / "sector_member_daily.jsonl"
        self.inputs = sample_data()
        latest, index, structure, _, audit = self.inputs
        self.day = latest["trade_date"]
        self.names = audit_industries(audit, self.day)
        sector, _, _ = build_sectors(latest, index, structure)
        self.snapshot = report(*self.inputs)
        (self.root / "data/latest.json").write_text(json.dumps(latest))
        self.sector.write_text(json.dumps(sector))
        self.audit.write_text(json.dumps(audit))
        self.members.write_text(json.dumps({"trade_date": self.day}) + "\n")
        self.theme.write_text(json.dumps(self.snapshot))

    def publish(self):
        block = next(x for x in embedded_python() if "AUXILIARY_STATUS" in x)
        env = dict(os.environ, PYTHONPATH=str(ROOT), GITHUB_STEP_SUMMARY=str(self.root / "summary"))
        return subprocess.check_output([sys.executable, "-c", block], cwd=self.root, env=env, text=True)

    def test_fallback_and_publication_share_the_same_check(self):
        fallback = next(x for x in embedded_python() if "derived_ready" in x)
        self.assertIn("all(check_daily(today).values())", fallback)
        self.assertTrue(all(check_daily(self.day, self.data).values()))
        self.assertIn("theme_evidence=COMPLETE", self.publish())
        self.assertTrue(self.theme.exists())
        self.assertTrue(self.members.exists())
        self.theme.write_text(json.dumps(dict(self.snapshot, schema_version=2)))
        self.assertFalse(check_daily(self.day, self.data)["theme_evidence"])
        self.assertTrue(self.theme.exists())
        result = self.publish()
        self.assertIn("theme_evidence=UNAVAILABLE", result)
        self.assertIn("::warning", result)
        self.assertFalse(self.theme.exists())
        self.assertTrue(self.audit.exists() and self.members.exists())

    def test_empty_and_smaller_limits_are_valid(self):
        ten = report(*self.inputs, crosscheck_limit=10)
        self.assertTrue(valid_shortlist(ten, self.day, self.names))
        for q in self.inputs[0]["stocks"].values():
            q.update(price=100, change_pct=0)
        empty = report(*self.inputs)
        self.assertEqual(empty["crosscheck_shortlist"], [])
        self.theme.write_text(json.dumps(empty))
        self.assertTrue(all(check_daily(self.day, self.data).values()))
        self.assertIn("theme_evidence=COMPLETE", self.publish())

    def test_reject_foreign_and_malformed_shortlists(self):
        s = self.snapshot
        row, = s["crosscheck_shortlist"]
        def leads(*rows):
            return dict(s, crosscheck_shortlist=list(rows), scan_summary=dict(
                s["scan_summary"], crosscheck_shortlist_count=len(rows), qualified_before_limit=len(rows)))

        for bad in (
            None, [], dict(s, schema_version=1), dict(s, extra_shortlist=[{}]),
            dict(s, catalog_as_of_date=None), dict(s, catalog_as_of_date="2026-10-13"),
            dict(s, scan_summary=[]), dict(s, trade_date="2026-10-08"),
            dict(s, scan_summary=dict(s["scan_summary"], crosscheck_limit=21)),
            dict(s, crosscheck_shortlist=[]), leads(row, dict(row, rank=2)),
            leads(dict(row, industry_code="S999999")), leads(dict(row, industry_code="S1001")),
            leads(dict(row, industry_name="wrong")), leads(dict(row, rank=True)),
            leads(dict(row, automatic_trend_admission=True)), leads(dict(row, score=float("nan"))),
            leads(dict(row, relative_1d_vs_market_median_pct=1)),
        ):
            with self.subTest(bad=bad):
                self.theme.write_text(json.dumps(bad))
                self.assertFalse(check_daily(self.day, self.data)["theme_evidence"])
                self.assertFalse(check_daily(self.day, self.data, prune=True)["theme_evidence"])
                self.assertFalse(self.theme.exists())
                self.assertTrue(self.audit.exists() and self.members.exists() and self.sector.exists())

    def test_bad_summary_and_missing_recommendations_preserve_model_inputs(self):
        from scripts.build_trend_model_input import write_model_input
        original = [p.read_bytes() for p in (self.audit, self.members)]
        self.sector.write_text("{")
        states = check_daily(self.day, self.data, prune=True)
        self.assertFalse(states["sector_discovery"])
        self.assertTrue(states["theme_evidence"])
        self.assertFalse(self.sector.exists())
        self.theme.unlink()
        result = self.publish()
        self.assertIn("sector_discovery=UNAVAILABLE", result)
        self.assertIn("theme_evidence=UNAVAILABLE", result)
        self.assertEqual(original, [p.read_bytes() for p in (self.audit, self.members)])
        header = write_model_input(self.audit, self.data / "sector_discovery_model_input.jsonl")
        self.assertEqual(header["industry_count"], len(self.names))

    def test_stale_objective_data_cannot_verify_a_recommendation(self):
        self.audit.write_text(json.dumps(dict(self.inputs[-1], trade_date="2026-10-08")))
        self.assertFalse(any(check_daily(self.day, self.data).values()))
        results = self.publish()
        self.assertIn("sector_discovery=UNAVAILABLE", results)
        self.assertIn("theme_evidence=UNAVAILABLE", results)
        for path in (self.sector, self.theme, self.audit, self.members):
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
