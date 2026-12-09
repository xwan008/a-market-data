"""Use frozen real industry rows, never today's moving production files."""
import copy
import json
from pathlib import Path
import unittest

from scripts.industry_lifecycle import (
    industry_review_phase, industry_tracking_active, industry_route_confirmed,
    validate_industry_lifecycle,
)
from scripts.render_trend_report import render, research_input
from scripts.trend_research_boundary import active_baseline, assemble, retire_legacy_observation, ARCHIVE_FIELD, CONTRACT, CONTRACT_FIELD
from scripts.industry_lifecycle import industry_review_records
from scripts.trend_registry import validate as migration_gate
from scripts.validate_trend_publication_pair import validate as pair_gate
from datetime import datetime
from unittest.mock import patch

DATA = json.loads((Path(__file__).parent / "fixtures/trend_industry_report_20261124.json").read_text("utf-8"))


def rows(registry):
    return {r["industry_code"]: r for t in registry["trends"]
            for r in t["industry_assessments"]}


class TrendReportTests(unittest.TestCase):
    def test_real_close_continuity(self):
        before, after = rows(DATA["previous"]), rows(DATA["registry"])
        for code in before.keys() & after.keys():
            self.assertEqual(validate_industry_lifecycle(
                after[code], before[code], "2026-11-24"), [], code)
        self.assertEqual(industry_review_phase(after["S480301"]), ("D2", "PENDING", None))
        self.assertEqual(industry_review_phase(after["S410108"]), ("D3", "NOT_CONFIRMED", "2026-11-24"))
        self.assertFalse(industry_tracking_active(after["S330106"]))
        self.assertTrue(industry_tracking_active(after["S330102"]))
        self.assertEqual(industry_review_phase(after["S330102"]), ("D3", "INHERITED_CONFIRMED", None))
        self.assertTrue(industry_route_confirmed(after["S480201"]))
        self.assertEqual(industry_review_phase(after["S640701"]), ("D1", "PENDING", None))

    def test_actual_rendered_report_not_prompt_text(self):
        result = render(DATA["registry"], DATA["handoff"])
        active, exits = result.split("### 验证期限退出", 1)
        self.assertIn("银行－股份制银行Ⅲ | 候选趋势 | D2验证中", active)
        self.assertIn("银行－国有大型银行Ⅲ | 趋势确认 | D1历史确认", active)
        self.assertIn("白色家电－空调 | 观察 | D3历史确认", active)
        self.assertNotIn("核电运营－核力发电", active)
        self.assertIn("核电运营－核力发电 | D3未确认", exits)
        self.assertIn("白色家电－冰洗 | D3未确认", exits)
        self.assertNotIn("SW3_V1", result)
        self.assertNotIn("Git SHA", result)
        self.assertIn("高端PCB - 印制电路板", result)

    def test_same_day_does_not_advance_clock_twice(self):
        row = copy.deepcopy(rows(DATA["registry"])["S480301"])
        history = row["industry_lifecycle"]["cutover_baseline"]["state_history"]
        history.append({"trade_date": "2026-11-24", "event": "same_day_revision",
                        "from": "候选趋势", "to": "候选趋势"})
        self.assertEqual(industry_review_phase(row), ("D2", "PENDING", None))
        history.append({"trade_date": "2026-11-25", "from": "候选趋势", "to": "候选趋势"})
        self.assertEqual(industry_review_phase(row), ("D3", "NOT_CONFIRMED", "2026-11-25"))
        history.append({"trade_date": "2026-11-26", "from": "候选趋势", "to": "候选趋势"})
        self.assertEqual(industry_review_phase(row), ("D3", "NOT_CONFIRMED", "2026-11-25"))

    def test_expired_rows_are_not_next_session_research_input(self):
        view = research_input(DATA["registry"], DATA["handoff"])
        codes = {x["assessment"]["industry_code"] for x in view["active_industries"]}
        self.assertEqual(len(codes), 10)
        self.assertNotIn("S410108", codes)
        self.assertNotIn("S330106", codes)
        self.assertNotIn("S421001", codes)
        self.assertNotIn("S421002", codes)
        prior = rows(DATA["registry"])["S410108"]
        self.assertEqual(validate_industry_lifecycle(prior, prior, "2026-11-25"), [])
        wrong = copy.deepcopy(prior)
        wrong["evidence_trade_date"] = "2026-11-25"
        self.assertIn("S410108:expired_industry_requires_new_episode",
                      validate_industry_lifecycle(wrong, prior, "2026-11-25"))

    def test_deterministic_same_day_revision_audited_and_pair_checked(self):
        previous = copy.deepcopy(DATA["registry"])
        previous["generated_at"] = "2026-11-24T18:30:00+08:00"
        proposed = copy.deepcopy(previous)
        handoff = copy.deepcopy(DATA["handoff"])
        stamp = "2026-11-24T19:15:00+08:00"
        sha = DATA["source_blobs"]["registry"]
        proposed["generated_at"] = handoff["generated_at"] = stamp
        revision = {"previous_registry_blob_sha": sha,
                    "previous_generated_at": previous["generated_at"],
                    "revised_at": stamp,
                    "reason": "依据已核验的实际复核记录修正行业验证阶段及到期退出，不改变市场判断",
                    "changes": [],
                    "industry_review_results": industry_review_records(previous)}
        proposed["scan_audit"]["same_day_revisions"] = [revision]
        with patch("scripts.trend_registry.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat(stamp)
            clock.fromisoformat.side_effect = datetime.fromisoformat
            self.assertEqual(migration_gate(previous, proposed, sha), [])
            self.assertEqual(pair_gate(proposed, handoff), [])
            wrong = copy.deepcopy(proposed)
            wrong["scan_audit"]["same_day_revisions"][0]["industry_review_results"][0]["tracking_active"] = False
            self.assertIn("industry_review_revision_results_mismatch", migration_gate(previous, wrong, sha))
            self.assertIn("industry_review_revision_results_mismatch", pair_gate(wrong, handoff))
            wrong = copy.deepcopy(proposed)
            wrong["trends"][0]["market_state"] = "观察"
            self.assertIn("industry_review_revision_changed_original_research", migration_gate(previous, wrong, sha))

    def test_invalid_pair_blocks_render(self):
        handoff = copy.deepcopy(DATA["handoff"])
        handoff["signals"][0]["industry_display_names"] = ["错误"]
        with self.assertRaises(ValueError):
            render(DATA["registry"], handoff)

class ActiveResearchBoundaryTests(unittest.TestCase):
    def test_real_snapshot_preserves_exact_active_industry_rows(self):
        previous = DATA["registry"]
        original = copy.deepcopy(previous)
        view = research_input(previous, DATA["handoff"])
        expected = [(t["episode_id"], r) for t in previous["trends"]
                    for r in t["industry_assessments"] if industry_tracking_active(r)]
        actual = [(x["theme_episode_id"], x["assessment"])
                  for x in view["active_industries"]]
        self.assertEqual(actual, expected)
        self.assertEqual(previous, original)
        themes = {t["trend_name"]: t for t in view["active_themes"]}
        self.assertNotIn("核电运营", themes)
        self.assertNotIn("航空运输/机场", themes)
        self.assertNotIn("S330106", themes["白色家电"]["industry_codes"])
        self.assertNotIn("冰洗", json.dumps(themes["白色家电"], ensure_ascii=False))
        self.assertNotIn(ARCHIVE_FIELD, view)
        for phase in ("D1", "D2"):
            self.assertTrue(any(x["d123_stage"] == phase and
                                x["d123_decision"] == "PENDING"
                                for x in view["active_industries"]), phase)
        self.assertTrue(any(x["assessment"]["industry_code"] == "S330102"
                            for x in view["active_industries"]))

    def test_one_time_legacy_observation_retirement_only(self):
        previous = copy.deepcopy(DATA["registry"])
        previous["trade_date"] = "2026-12-08"
        # This fixture contains the real cutover observation and valid pending
        # industries. The cutover date is simulated, not a new research result.
        source = next(t for t in previous["trends"] if t["trend_name"] == "白色家电")
        row = next(a for a in source["industry_assessments"] if a["industry_code"] == "S330102")
        self.assertTrue(retire_legacy_observation(previous, row))
        baseline, receipt = active_baseline(previous)
        expected = [(t["episode_id"], a) for t in previous["trends"]
                    for a in t["industry_assessments"]
                    if industry_tracking_active(a) and not retire_legacy_observation(previous, a)]
        actual = [(t["episode_id"], a) for t in baseline["trends"]
                  for a in t["industry_assessments"]]
        self.assertEqual(actual, expected)
        self.assertNotIn(source["episode_id"], [t["episode_id"] for t in baseline["trends"]])
        self.assertTrue(any(a.get("reason") == "LEGACY_OBSERVATION_RETIREMENT"
                            and a["industry_code"] == "S330102" for a in receipt["industries"]))
        self.assertTrue(all(not retire_legacy_observation(previous, a)
                            for t in baseline["trends"] for a in t["industry_assessments"]))
        confirmed = copy.deepcopy(row)
        confirmed["market_state"] = "趋势确认"
        self.assertFalse(retire_legacy_observation(previous, confirmed))
        reconfirmed = copy.deepcopy(row)
        reconfirmed["industry_lifecycle"]["cutover_baseline"]["state_history"] += [
            {"trade_date": "2026-12-01", "from": "观察", "to": "趋势确认"},
            {"trade_date": "2026-12-02", "from": "趋势确认", "to": "观察"},
        ]
        self.assertFalse(retire_legacy_observation(previous, reconfirmed))
        previous["scan_audit"][CONTRACT_FIELD] = CONTRACT
        self.assertFalse(retire_legacy_observation(previous, row))

    def test_mixed_evidence_for_active_industry_is_not_deleted_by_name(self):
        previous = copy.deepcopy(DATA["registry"])
        source = next(t for t in previous["trends"] if t["trend_name"] == "白色家电")
        mixed = {"industry_code": "S330102", "finding": "空调需求改善；冰洗需求承压",
                 "source": "https://example.org/report"}
        retired = {"industry_code": "S330106", "finding": "冰洗需求承压"}
        source["supporting_evidence"] = [mixed, retired]
        view = research_input(previous, DATA["handoff"])
        theme = next(t for t in view["active_themes"] if t["trend_name"] == "白色家电")
        self.assertEqual(theme["supporting_evidence"], [mixed])

    def test_live_child_in_continued_theme_cannot_silently_disappear(self):
        previous = copy.deepcopy(DATA["registry"])
        baseline, _ = active_baseline(previous)
        source = next(t for t in baseline["trends"] if any(
            a["market_state"] in {"观察", "候选趋势"} for a in t["industry_assessments"]))
        # The report fixture omits parent history; supply only the unit fixture.
        prior = next(t for t in previous["trends"] if t["episode_id"] == source["episode_id"])
        prior["state_history"] = []
        code = next(a["industry_code"] for a in source["industry_assessments"]
                    if a["market_state"] in {"观察", "候选趋势"})
        current = copy.deepcopy(source)
        current["industry_assessments"] = [a for a in current["industry_assessments"]
                                           if a["industry_code"] != code]
        current["state_history_append"] = []
        draft = self.draft(previous)
        draft["trends"] = [current]
        proposed = assemble(previous, draft, "a" * 40)
        errors = migration_gate(previous, proposed, "a" * 40)
        self.assertIn(f"{source['episode_id']}:{code}:active_industry_silently_removed", errors)

    def test_only_retired_baseline_can_be_cleaned_without_fake_review(self):
        previous = copy.deepcopy(DATA["registry"])
        previous["trends"] = [t for t in previous["trends"] if
                              t["trend_name"] == "核电运营"]
        self.assertEqual(len(previous["trends"]), 1)
        baseline, receipt = active_baseline(previous)
        self.assertEqual(baseline["trends"], [])
        self.assertEqual(len(receipt["themes"]), 1)
        self.assertEqual(receipt["industries"][0]["industry_code"], "S410108")
        draft = self.draft(previous)
        sha = "a" * 40
        proposed = assemble(previous, draft, sha)
        self.assertEqual(migration_gate(previous, proposed, sha), [])
        self.assertEqual(proposed["scan_audit"][CONTRACT_FIELD], CONTRACT)
        self.assertNotIn("invalidated_history", proposed)
        wrong = copy.deepcopy(proposed)
        wrong["scan_audit"]["state_migration_gate"][ARCHIVE_FIELD]["themes"] = []
        self.assertIn("active_baseline_archive_mismatch",
                      migration_gate(previous, wrong, sha))

    @staticmethod
    def draft(previous):
        return {"schema_version": 2, "result_kind": "a_share_trend_registry",
                "status": "COMPLETE", "trade_date": "2026-11-25", "trends": [],
                "scan_audit": {"sw3_lifecycle_contract": "SW3_V1",
                               "full_market_scan_completed": True,
                               "state_migration_gate": {"reviews": [], "exits": []}}}

    def test_active_themes_cannot_be_silently_dropped(self):
        previous = DATA["registry"]
        proposed = assemble(previous, self.draft(previous), "a" * 40)
        errors = migration_gate(previous, proposed, "a" * 40)
        baseline, receipt = active_baseline(previous)
        for theme in baseline["trends"]:
            self.assertIn(theme["episode_id"] + ":active_silently_removed", errors)
        for episode in receipt["themes"]:
            self.assertNotIn(episode + ":active_silently_removed", errors)

    def test_preserve_pending_theme_and_independent_commodity_anchor(self):
        previous = copy.deepcopy(DATA["registry"])
        template = next(t for t in previous["trends"] if t["trend_name"] == "核电运营")
        commodity, pending = copy.deepcopy(template), copy.deepcopy(template)
        commodity.update(trend_basis="COMMODITY", trend_name="商品锚",
                         episode_id="商品锚#2026-11-20")
        pending.update(trend_name="有效验证主题", episode_id="有效验证主题#2026-11-20",
                       d123_stage="D2", d123_decision="PENDING")
        previous["trends"] = [commodity, pending]
        baseline, _ = active_baseline(previous)
        self.assertEqual([t["episode_id"] for t in baseline["trends"]],
                         [commodity["episode_id"], pending["episode_id"]])
        self.assertTrue(all(not t["industry_assessments"] for t in baseline["trends"]))

    def test_program_reattaches_theme_history_without_model_copy(self):
        # The report fixture intentionally omits theme-level publication history.
        # Supply a synthetic, immutable history only for this assembly unit test.
        previous = copy.deepcopy(DATA["registry"])
        source = next(t for t in previous["trends"] if t["trend_name"] == "白色家电")
        source["state_history"] = [
            {"trade_date": "2026-11-24", "from": "候选趋势", "to": "观察"}
        ]
        baseline, _ = active_baseline(previous)
        prior = next(t for t in baseline["trends"] if t["trend_name"] == "白色家电")
        current = copy.deepcopy(prior)
        history = current.pop("state_history")
        event = {"trade_date": "2026-11-25", "from": "观察", "to": "观察"}
        current["state_history_append"] = [event]
        draft = self.draft(previous)
        draft["trends"] = [current]
        proposed = assemble(previous, draft, "a" * 40)
        self.assertEqual(proposed["trends"][0]["state_history"], history + [event])
        self.assertEqual(prior["state_history"], history)
        self.assertNotIn("state_history_append", proposed["trends"][0])

    def test_actual_close_assembly_cli_replay(self):
        """Replay actual Dec 7 -> Dec 8 decisions through the new CLI, no writes."""
        import hashlib
        import subprocess
        import sys
        import tempfile

        root = Path(__file__).resolve().parents[1]
        archive = root / "validation" / "archive"
        previous_path = archive / "2026-12-07" / "trend_registry.json"
        previous_handoff = previous_path.with_name("trend_handoff.json")
        published_path = archive / "2026-12-08" / "trend_registry.json"
        published_handoff = published_path.with_name("trend_handoff.json")
        raw = previous_path.read_bytes()
        sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw).hexdigest()
        previous = json.loads(raw)
        original = json.loads(published_path.read_text("utf-8"))
        handoff = json.loads(published_handoff.read_text("utf-8"))
        self.assertEqual(sha, original["scan_audit"]["state_migration_gate"]["previous_registry_blob_sha"])
        base, receipt = active_baseline(previous)
        prior = {t["episode_id"]: t for t in base["trends"]}
        retired = set(receipt["themes"])
        draft = copy.deepcopy(original)
        draft["trends"] = [t for t in draft["trends"] if t["episode_id"] not in retired]
        gate = draft["scan_audit"]["state_migration_gate"]
        gate["reviews"] = [r for r in gate["reviews"] if r["episode_id"] not in retired]
        expected_histories = {}
        for theme in draft["trends"]:
            old = prior.get(theme["episode_id"])
            if old is None:
                continue
            expected_histories[theme["episode_id"]] = copy.deepcopy(theme["state_history"])
            n = len(old["state_history"])
            self.assertEqual(theme["state_history"][:n], old["state_history"])
            theme["state_history_append"] = theme.pop("state_history")[n:]
            removed = {r["industry_code"] for r in receipt["industries"]
                       if r["theme_episode_id"] == theme["episode_id"]}
            theme["industry_assessments"] = [a for a in theme["industry_assessments"]
                                             if a["industry_code"] not in removed]
            identities = [(c, n) for c, n in zip(theme["industry_codes"], theme["industry_names"])
                          if c not in removed]
            theme["industry_codes"] = [c for c, _ in identities]
            theme["industry_names"] = [n for _, n in identities]
            audit = theme["confirmation_audit"]
            audit["core_industry_codes"] = [c for c in audit["core_industry_codes"] if c not in removed]
            surge = old.get("surge_followup")
            if surge:
                if surge["decision"] == "PENDING":
                    theme["surge_followup"]["sessions_append"] = theme["surge_followup"].pop("sessions")[len(surge["sessions"]):]
                else:
                    theme.pop("surge_followup", None)
        for exit_review in gate["exits"]:
            old = prior[exit_review["episode_id"]]
            surge = old.get("surge_followup")
            if surge and surge["decision"] == "PENDING":
                final = exit_review["d123_final_audit"]["surge_followup"]
                final["sessions_append"] = final.pop("sessions")[len(surge["sessions"]):]
        with tempfile.TemporaryDirectory() as temp:
            draft_path = Path(temp) / "draft.json"
            output = Path(temp) / "assembled.json"
            draft_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            command = [sys.executable, str(root / "scripts" / "trend_research_boundary.py"),
                       "--previous", str(previous_path), "--previous-handoff", str(previous_handoff),
                       "--previous-blob-sha", sha, "--draft", str(draft_path),
                       "--proposed-handoff", str(published_handoff), "--output", str(output)]
            result = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout), {"status": "PASS"})
            assembled = json.loads(output.read_text("utf-8"))
            self.assertEqual(pair_gate(assembled, handoff), [])
            expected = [(t["episode_id"], a) for t in original["trends"]
                        for a in t["industry_assessments"] if industry_tracking_active(a)]
            actual = [(t["episode_id"], a) for t in assembled["trends"]
                      for a in t["industry_assessments"] if industry_tracking_active(a)]
            self.assertEqual(actual, expected)
            for theme in assembled["trends"]:
                if theme["episode_id"] in expected_histories:
                    self.assertEqual(theme["state_history"], expected_histories[theme["episode_id"]])
            self.assertEqual(assembled["scan_audit"]["state_migration_gate"]["exits"],
                             original["scan_audit"]["state_migration_gate"]["exits"])
            # The pre-cutover replay keeps the prior valid scope; the real
            # December 8 research projection applies the authorized cleanup.
            self.assertEqual(len(research_input(original, handoff)["active_industries"]), 5)
            self.assertTrue(render(assembled, handoff))
            output.unlink()
            command[command.index("--previous-blob-sha") + 1] = "0" * 40
            blocked = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertFalse(output.exists())
        print("ACTIVE_ASSEMBLY_CLI_REPLAY_OK: 2026-12-07 -> 2026-12-08")




if __name__ == "__main__":
    unittest.main()
