"""Regression tests for optional Python evidence publishing and readback guards."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_auxiliary_contracts_and_missing_files_fail_closed(self):
        block = next(x for x in embedded_python() if "AUXILIARY_STATUS" in x)
        day = "2026-10-12"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "data/research").mkdir(parents=True)
            (root / "data/latest.json").write_text(json.dumps({"trade_date": day}))
            sector = root / "data/research/sector_discovery_snapshot.json"
            audit = root / "data/research/sector_discovery_audit.json"
            members = root / "data/research/sector_member_daily.jsonl"
            members.write_text(json.dumps({"trade_date": day}) + "\n")
            theme = root / "data/research/theme_evidence_snapshot.json"
            sector.write_text(json.dumps({
                "schema_version": 2, "result_kind": "sector_discovery_snapshot",
                "trade_date": day, "no_trade_signal": True, "status": "COMPLETE",
                "scan_audit": {"scan_scope": "MAPPED_SW_LEVEL3_ONLY"}}))
            audit.write_text(json.dumps({"schema_version": 1, "trade_date": day,
                "scan_scope": "MAPPED_SW_LEVEL3_ONLY", "industry_count": 2,
                "sectors": [{"id": "industry:S100101"}, {"id": "industry:S100102"}]}))
            snapshot = {
                "schema_version": 2, "result_kind": "a_share_theme_evidence_snapshot",
                "trade_date": day, "status": "COMPLETE", "point_in_time_eligible": True,
                "generated_at": day + "T17:00:00+08:00", "catalog_version": "test",
                "mapping_semantics": "SW_L3_ONLY;SW_L2_AND_CORE_THEME_PEERS_DEDUPLICATED_EX_SELF",
                "catalog_as_of_date": "2026-10-11", "no_trade_signal": True,
                "auxiliary_only": True, "candidate_types": ["SW_L3"],
                "decision_authority": "independent_model_research_only",
                "scan_summary": {"crosscheck_limit": 20, "crosscheck_shortlist_count": 0},
                "crosscheck_shortlist": []}
            theme.write_text(json.dumps(snapshot))
            env = os.environ.copy()
            env["GITHUB_STEP_SUMMARY"] = str(root / "summary.md")
            a = subprocess.run([sys.executable, "-c", block], cwd=root,
                               env=env, capture_output=True, text=True)
            self.assertEqual(a.returncode, 0, a.stderr)
            self.assertIn("sector_discovery=COMPLETE", a.stdout)
            self.assertIn("theme_evidence=COMPLETE", a.stdout)
            self.assertTrue(sector.exists())
            self.assertTrue(members.exists())
            self.assertTrue(theme.exists())

            def publish(payload):
                theme.write_text(json.dumps(payload))
                result = subprocess.run([sys.executable, "-c", block], cwd=root,
                                        env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(sector.exists())
                return result.stdout

            def shortlist(codes):
                rows = [{"rank": i, "industry_code": code, "automatic_trend_admission": False}
                        for i, code in enumerate(codes, 1)]
                return dict(snapshot, crosscheck_shortlist=rows, scan_summary={
                    "crosscheck_limit": 20, "crosscheck_shortlist_count": len(rows)})

            self.assertIn("theme_evidence=COMPLETE", publish(shortlist(["S100101"])))
            for invalid in (dict(snapshot, schema_version=1),
                            dict(snapshot, extra_shortlist=[{}]),
                            shortlist(["S1001"]),
                            shortlist(["S100101", "S100101"]),
                            shortlist([f"S{n:06d}" for n in range(21)])):
                with self.subTest(invalid=invalid):
                    self.assertIn("theme_evidence=UNAVAILABLE", publish(invalid))
                    self.assertFalse(theme.exists())

            # Old or future-dated evidence is removed, not silently committed.
            theme.write_text(json.dumps(dict(snapshot, catalog_as_of_date="2026-10-13")))
            audit.write_text(json.dumps({"schema_version": 1, "trade_date": "2026-10-09"}))
            b = subprocess.run([sys.executable, "-c", block], cwd=root,
                               env=env, capture_output=True, text=True)
            self.assertEqual(b.returncode, 0, b.stderr)
            self.assertIn("sector_discovery=UNAVAILABLE", b.stdout)
            self.assertIn("theme_evidence=UNAVAILABLE", b.stdout)
            self.assertFalse(sector.exists())
            self.assertFalse(audit.exists())
            self.assertFalse(members.exists())
            self.assertFalse(theme.exists())
            self.assertIn("::warning", b.stdout)


if __name__ == "__main__":
    unittest.main()
