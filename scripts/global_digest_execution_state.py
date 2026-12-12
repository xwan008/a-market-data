"""Fail-closed state ledger for the model-operated global digest research run.

The model owns research and evidence collection. This module validates its run-scoped
ledger; it does not collect sources, persist production data, or publish a digest.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

PHASES = (
    "INIT", "DATA_READY", "SCREENING", "RESEARCH",
    "SUPPLEMENT", "CALENDAR", "AUDIT", "PUBLISH",
)
TOPIC_DIRECTIONS = (
    "macro_cn", "macro_intl", "tech_cn", "tech_intl",
    "society_cn", "society_intl",
)
DIRECTIONS = ("markets", *TOPIC_DIRECTIONS, "calendar")
TERMINAL = {"COMPLETED", "NO_NEW", "BLOCKED"}
TOPIC_TERMINAL = TERMINAL
ALLOWED_TRANSITIONS = {
    "INIT": {"DATA_READY"},
    "DATA_READY": {"SCREENING"},
    "SCREENING": {"RESEARCH"},
    "RESEARCH": {"SUPPLEMENT"},
    "SUPPLEMENT": {"CALENDAR"},
    "CALENDAR": {"AUDIT"},
    "AUDIT": {"PUBLISH"},
    "PUBLISH": set(),
}


def new_ledger(edition: dict[str, str], snapshot_sha: str,
               protocol_sha: str) -> dict[str, Any]:
    """Create a fresh ledger. A different edition or input SHA requires a new run."""
    return {
        "schema_version": 1,
        "edition": edition,
        "snapshot_sha": snapshot_sha,
        "protocol_sha": protocol_sha,
        "phase": "INIT",
        "phase_history": ["INIT"],
        "directions": {
            key: {
                "status": "PENDING",
                "screening_complete": key not in TOPIC_DIRECTIONS,
                "supplement_required": False,
                "supplement_attempted": False,
                "supplement_attempt_count": 0,
                "supplement_result": None,
                "attempts": [],
                "evidence_count": 0,
                "finding": None,
            } for key in DIRECTIONS
        },
        "calendar_coverage": {"china_checked": False, "international_checked": False},
        "body_reads": [],
        "body_read_budget": 50,
        "current_evidence_count": 0,
        "audit_passed": False,
        "publish_status": "NOT_ELIGIBLE",
    }


def advance_phase(ledger: dict[str, Any], next_phase: str) -> None:
    current = ledger.get("phase")
    if next_phase not in ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(f"ILLEGAL_PHASE_TRANSITION:{current}->{next_phase}")
    ledger["phase"] = next_phase
    ledger.setdefault("phase_history", []).append(next_phase)


def record_body_read(ledger: dict[str, Any], url: str, outcome: str) -> None:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("BODY_READ_URL_REQUIRED")
    if any(row.get("url") == url for row in ledger.get("body_reads", [])):
        raise ValueError("DUPLICATE_BODY_READ")
    if len(ledger.get("body_reads", [])) >= 50:
        raise ValueError("BODY_READ_BUDGET_EXCEEDED")
    if outcome not in {"READ", "FAILED", "INSUFFICIENT"}:
        raise ValueError("INVALID_BODY_READ_OUTCOME")
    ledger.setdefault("body_reads", []).append({"url": url, "outcome": outcome})


def publish_blockers(ledger: dict[str, Any]) -> list[str]:
    """Return every reason formal publication is not permitted."""
    errors: list[str] = []
    if ledger.get("schema_version") != 1:
        errors.append("LEDGER_SCHEMA_INVALID")
    if not ledger.get("edition") or not ledger.get("snapshot_sha") or not ledger.get("protocol_sha"):
        errors.append("RUN_IDENTITY_INCOMPLETE")
    if ledger.get("phase") != "AUDIT":
        errors.append("AUDIT_PHASE_NOT_REACHED")
    expected_history = list(PHASES[:PHASES.index("AUDIT") + 1])
    if ledger.get("phase_history") != expected_history:
        errors.append("PHASE_HISTORY_INVALID")
    if ledger.get("audit_passed") is not True:
        errors.append("FINAL_AUDIT_NOT_PASSED")
    if ledger.get("body_read_budget") != 50:
        errors.append("BODY_READ_BUDGET_MISMATCH")
    reads = ledger.get("body_reads", [])
    if not isinstance(reads, list) or len(reads) > 50:
        errors.append("BODY_READ_BUDGET_EXCEEDED")
        reads = []
    urls = [x.get("url") for x in reads if isinstance(x, dict)]
    if len(urls) != len(set(urls)):
        errors.append("DUPLICATE_BODY_READ")
    if ledger.get("current_evidence_count", 0) < 1:
        errors.append("NO_TRUSTED_CURRENT_EVIDENCE")

    directions = ledger.get("directions", {})
    for key in DIRECTIONS:
        row = directions.get(key) if isinstance(directions, dict) else None
        if not isinstance(row, dict):
            errors.append(f"DIRECTION_MISSING:{key}")
            continue
        status = row.get("status")
        if status not in TERMINAL:
            errors.append(f"DIRECTION_NOT_TERMINAL:{key}:{status}")
        if status == "NO_NEW" and not row.get("finding"):
            errors.append(f"NO_NEW_WITHOUT_RESEARCH_FINDING:{key}")
        if status == "COMPLETED" and row.get("evidence_count", 0) < 1:
            errors.append(f"COMPLETED_WITHOUT_EVIDENCE:{key}")
        if status == "BLOCKED":
            attempts = row.get("attempts") or []
            if not attempts or not any(
                isinstance(a, dict) and a.get("attempted") is True and a.get("result")
                for a in attempts
            ):
                errors.append(f"BLOCKED_WITHOUT_ACTUAL_ATTEMPT:{key}")
            if not any(
                isinstance(a, dict) and a.get("alternative_checked") is True
                for a in attempts
            ):
                errors.append(f"BLOCKED_WITHOUT_ALTERNATIVE:{key}")
        if key in TOPIC_DIRECTIONS:
            if row.get("screening_complete") is not True:
                errors.append(f"SCREENING_INCOMPLETE:{key}")
            if row.get("supplement_attempt_count", 0) > 1:
                errors.append(f"SUPPLEMENT_ATTEMPT_LIMIT_EXCEEDED:{key}")
            if row.get("supplement_required") is True:
                if row.get("supplement_attempted") is not True or row.get("supplement_attempt_count") != 1 or not row.get("supplement_result"):
                    errors.append(f"REQUIRED_SUPPLEMENT_NOT_COMPLETED:{key}")
        if key == "calendar":
            coverage = ledger.get("calendar_coverage", {})
            if coverage.get("china_checked") is not True:
                errors.append("CALENDAR_CHINA_NOT_CHECKED")
            if coverage.get("international_checked") is not True:
                errors.append("CALENDAR_INTERNATIONAL_NOT_CHECKED")
    return errors


def can_publish(ledger: dict[str, Any]) -> bool:
    return not publish_blockers(ledger)


def self_test() -> None:
    edition = {"date": "2026-12-12", "session": "evening"}
    state = new_ledger(edition, "snapshot-sha", "protocol-sha")
    assert not can_publish(state)
    try:
        advance_phase(state, "PUBLISH")
    except ValueError:
        pass
    else:
        raise AssertionError("phase skip was accepted")

    # A fully evidenced fixture can pass the gate.
    for phase in PHASES[1:-1]:
        advance_phase(state, phase)
    for key, row in state["directions"].items():
        row["status"] = "COMPLETED"
        row["screening_complete"] = True
        row["finding"] = "fixture reviewed"
        row["evidence_count"] = 1
    state["calendar_coverage"] = {"china_checked": True, "international_checked": True}
    state["current_evidence_count"] = 1
    state["audit_passed"] = True
    assert can_publish(state), publish_blockers(state)

    # Missing screening, required supplement, blocked without evidence, and
    # a missing calendar region each independently close the gate.
    state["directions"]["macro_cn"]["screening_complete"] = False
    assert "SCREENING_INCOMPLETE:macro_cn" in publish_blockers(state)
    state["directions"]["macro_cn"]["screening_complete"] = True
    state["directions"]["macro_intl"]["supplement_required"] = True
    assert "REQUIRED_SUPPLEMENT_NOT_COMPLETED:macro_intl" in publish_blockers(state)
    state["directions"]["macro_intl"].update(supplement_attempted=True, supplement_attempt_count=1, supplement_result="no usable source after alternatives")
    assert "REQUIRED_SUPPLEMENT_NOT_COMPLETED:macro_intl" not in publish_blockers(state)
    state["directions"]["tech_cn"].update(status="BLOCKED", attempts=[])
    assert "BLOCKED_WITHOUT_ACTUAL_ATTEMPT:tech_cn" in publish_blockers(state)
    state["directions"]["tech_cn"]["attempts"] = [{"attempted": True, "result": "timeout", "alternative_checked": True}]
    assert "BLOCKED_WITHOUT_ACTUAL_ATTEMPT:tech_cn" not in publish_blockers(state)
    state["calendar_coverage"]["international_checked"] = False
    assert "CALENDAR_INTERNATIONAL_NOT_CHECKED" in publish_blockers(state)

    # Every body read, including a failed read, consumes the fixed budget.
    budget = new_ledger(edition, "s", "p")
    for i in range(50):
        record_body_read(budget, f"https://example.test/{i}", "FAILED")
    try:
        record_body_read(budget, "https://example.test/51", "READ")
    except ValueError as exc:
        assert str(exc) == "BODY_READ_BUDGET_EXCEEDED"
    else:
        raise AssertionError("body read budget was exceeded")
    print("Global digest state-machine self-tests passed")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--validate-state", type=Path)
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.validate_state:
        ledger = json.loads(args.validate_state.read_text(encoding="utf-8"))
        blockers = publish_blockers(ledger)
        print(json.dumps({"can_publish": not blockers, "blockers": blockers}, ensure_ascii=False))
        raise SystemExit(0 if not blockers else 1)
    parser.error("choose --self-test or --validate-state")


if __name__ == "__main__":
    main()
