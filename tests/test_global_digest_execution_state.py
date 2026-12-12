"""Regression tests for the global digest model research state machine."""
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from global_digest_execution_state import (
    PHASES, advance_phase, can_publish, new_ledger,
    publish_blockers, record_body_read,
)


class GlobalDigestExecutionStateTests(unittest.TestCase):
    def complete_fixture(self):
        state = new_ledger(
            {"date": "2026-12-12", "session": "evening"},
            "snapshot-sha", "protocol-sha",
        )
        for phase in PHASES[1:-1]:
            advance_phase(state, phase)
        for key, row in state["directions"].items():
            row.update(status="COMPLETED", screening_complete=True, finding="reviewed", evidence_count=1)
        state["calendar_coverage"] = {"china_checked": True, "international_checked": True}
        state["current_evidence_count"] = 1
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

    def test_no_new_requires_an_actual_finding(self):
        state = self.complete_fixture()
        state["directions"]["society_cn"].update(status="NO_NEW", finding=None)
        self.assertIn("NO_NEW_WITHOUT_RESEARCH_FINDING:society_cn", publish_blockers(state))

    def test_completed_requires_supporting_evidence(self):
        state = self.complete_fixture()
        state["directions"]["macro_cn"]["evidence_count"] = 0
        self.assertIn("COMPLETED_WITHOUT_EVIDENCE:macro_cn", publish_blockers(state))

    def test_blocked_requires_attempt_and_alternative(self):
        state = self.complete_fixture()
        row = state["directions"]["tech_intl"]
        row.update(status="BLOCKED", attempts=[{"attempted": True, "result": "timeout"}])
        self.assertIn("BLOCKED_WITHOUT_ALTERNATIVE:tech_intl", publish_blockers(state))
        row["attempts"][0]["alternative_checked"] = True
        self.assertNotIn("BLOCKED_WITHOUT_ALTERNATIVE:tech_intl", publish_blockers(state))

    def test_required_supplement_blocks_until_attempted(self):
        state = self.complete_fixture()
        row = state["directions"]["macro_intl"]
        row["supplement_required"] = True
        self.assertIn("REQUIRED_SUPPLEMENT_NOT_COMPLETED:macro_intl", publish_blockers(state))
        row.update(supplement_attempted=True, supplement_attempt_count=1, supplement_result="checked alternatives")
        row["supplement_attempt_count"] = 2
        self.assertIn("SUPPLEMENT_ATTEMPT_LIMIT_EXCEEDED:macro_intl", publish_blockers(state))
        row["supplement_attempt_count"] = 1
        self.assertNotIn("REQUIRED_SUPPLEMENT_NOT_COMPLETED:macro_intl", publish_blockers(state))

    def test_both_calendar_regions_are_required(self):
        state = self.complete_fixture()
        state["calendar_coverage"]["china_checked"] = False
        self.assertIn("CALENDAR_CHINA_NOT_CHECKED", publish_blockers(state))

    def test_every_body_read_counts_and_urls_are_unique(self):
        state = new_ledger({"date": "2026-12-12", "session": "evening"}, "s", "p")
        record_body_read(state, "https://example.test/a", "FAILED")
        with self.assertRaisesRegex(ValueError, "DUPLICATE_BODY_READ"):
            record_body_read(state, "https://example.test/a", "READ")
        for i in range(49):
            record_body_read(state, f"https://example.test/{i}", "INSUFFICIENT")
        with self.assertRaisesRegex(ValueError, "BODY_READ_BUDGET_EXCEEDED"):
            record_body_read(state, "https://example.test/overflow", "READ")

    def test_publish_requires_final_audit_and_current_evidence(self):
        state = self.complete_fixture()
        state["audit_passed"] = False
        self.assertIn("FINAL_AUDIT_NOT_PASSED", publish_blockers(state))
        state["audit_passed"] = True
        state["current_evidence_count"] = 0
        self.assertIn("NO_TRUSTED_CURRENT_EVIDENCE", publish_blockers(state))


if __name__ == "__main__":
    unittest.main()
