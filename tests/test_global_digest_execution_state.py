"""Regression tests for pre-collected global digest research gates."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from global_digest_execution_state import (
    PHASES, advance_phase, can_publish, new_ledger, publish_blockers, record_evidence,
)


class GlobalDigestExecutionStateTests(unittest.TestCase):
    def complete_fixture(self):
        state = new_ledger({"date": "2026-12-12", "session": "evening"}, "snapshot-sha", "protocol-sha")
        for phase in PHASES[1:-1]:
            advance_phase(state, phase)
        for key, row in state["directions"].items():
            row.update(status="COMPLETED", screening_complete=True, finding="reviewed")
            record_evidence(state, f"article-{key}", f"sha-{key}",
                            "MARKET_DATA" if key == "markets" else "CALENDAR_DATA" if key == "calendar" else "FULL_TEXT", key)
        state["calendar_coverage"] = {"china_checked": True, "international_checked": True}
        state["audit_passed"] = True
        return state

    def test_all_eight_directions_are_required(self):
        state = self.complete_fixture()
        del state["directions"]["society_intl"]
        self.assertIn("DIRECTION_MISSING:society_intl", publish_blockers(state))

    def test_cannot_skip_phases(self):
        state = new_ledger({"date": "2026-12-12", "session": "evening"}, "s", "p")
        with self.assertRaisesRegex(ValueError, "ILLEGAL_PHASE_TRANSITION"):
            advance_phase(state, "RESEARCH")

    def test_unexecuted_direction_blocks_publication(self):
        state = self.complete_fixture()
        state["directions"]["macro_intl"]["status"] = "UNEXECUTED"
        self.assertFalse(can_publish(state))

    def test_no_new_requires_a_research_finding(self):
        state = self.complete_fixture()
        state["directions"]["society_cn"].update(status="NO_NEW", finding=None)
        self.assertIn("NO_NEW_WITHOUT_RESEARCH_FINDING:society_cn", publish_blockers(state))

    def test_completed_requires_snapshot_evidence(self):
        state = self.complete_fixture()
        state["directions"]["macro_cn"]["evidence_count"] = 0
        self.assertIn("COMPLETED_WITHOUT_EVIDENCE:macro_cn", publish_blockers(state))

    def test_completed_news_direction_requires_full_text(self):
        state = self.complete_fixture()
        state["evidence_refs"] = [x for x in state["evidence_refs"] if x["direction"] != "macro_cn"]
        state["current_evidence_count"] = len(state["evidence_refs"])
        state["directions"]["macro_cn"]["evidence_count"] = 0
        self.assertIn("TOPIC_STATUS_WITHOUT_FULL_TEXT:macro_cn", publish_blockers(state))

    def test_blocked_requires_collection_diagnostics_not_web_attempts(self):
        state = self.complete_fixture()
        row = state["directions"]["tech_intl"]
        row.update(status="BLOCKED", block_reason="No captured article text", collection_refs=["techmeme_rss:HTTP_403"])
        self.assertNotIn("BLOCKED_WITHOUT_COLLECTION_DIAGNOSTICS:tech_intl", publish_blockers(state))
        row.update(block_reason=None, collection_refs=[])
        self.assertIn("BLOCKED_WITHOUT_COLLECTION_DIAGNOSTICS:tech_intl", publish_blockers(state))

    def test_both_calendar_regions_are_required(self):
        state = self.complete_fixture()
        state["calendar_coverage"]["china_checked"] = False
        self.assertIn("CALENDAR_CHINA_NOT_CHECKED", publish_blockers(state))

    def test_evidence_refs_are_unique_and_counted(self):
        state = new_ledger({"date": "2026-12-12", "session": "evening"}, "s", "p")
        record_evidence(state, "article-1", "sha-1", "FULL_TEXT", "macro_cn")
        with self.assertRaisesRegex(ValueError, "DUPLICATE_EVIDENCE_REFERENCE"):
            record_evidence(state, "article-1", "sha-1", "FULL_TEXT", "macro_cn")
        state["current_evidence_count"] = 0
        self.assertIn("EVIDENCE_COUNT_MISMATCH", publish_blockers(state))

    def test_external_search_is_prohibited(self):
        state = self.complete_fixture()
        state["external_search_performed"] = True
        self.assertIn("EXTERNAL_SEARCH_PROHIBITED", publish_blockers(state))

    def test_only_snapshot_evidence_types_are_accepted(self):
        state = new_ledger({"date": "2026-12-12", "session": "evening"}, "s", "p")
        with self.assertRaisesRegex(ValueError, "INVALID_EVIDENCE_TYPE"):
            record_evidence(state, "article-1", "sha-1", "WEB_SEARCH", "macro_cn")


if __name__ == "__main__":
    unittest.main()
