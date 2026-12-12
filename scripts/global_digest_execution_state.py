"""Fail-closed ledger validator for pre-collected global digest research."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

PHASES = ("INIT", "DATA_READY", "CONTENT_READY", "SCREENING", "RESEARCH", "CALENDAR", "AUDIT", "PUBLISH")
TOPIC_DIRECTIONS = ("macro_cn", "macro_intl", "tech_cn", "tech_intl", "society_cn", "society_intl")
DIRECTIONS = ("markets", *TOPIC_DIRECTIONS, "calendar")
TERMINAL = {"COMPLETED", "NO_NEW", "BLOCKED"}
EVIDENCE_TYPES = {"FULL_TEXT", "SUMMARY_ONLY", "TOPIC_SIGNAL", "MARKET_DATA", "CALENDAR_DATA"}
ALLOWED_TRANSITIONS = {phase: ({PHASES[i + 1]} if i + 1 < len(PHASES) else set())
                       for i, phase in enumerate(PHASES)}


def new_ledger(edition: dict[str, str], snapshot_sha: str,
               protocol_sha: str) -> dict[str, Any]:
    return {
        "schema_version": 2, "edition": edition, "snapshot_sha": snapshot_sha,
        "protocol_sha": protocol_sha, "phase": "INIT", "phase_history": ["INIT"],
        "directions": {
            key: {"status": "PENDING", "screening_complete": key not in TOPIC_DIRECTIONS,
                  "candidate_count": 0, "full_text_count": 0, "summary_only_count": 0,
                  "unavailable_count": 0, "evidence_count": 0, "finding": None,
                  "block_reason": None, "collection_refs": []}
            for key in DIRECTIONS
        },
        "calendar_coverage": {"china_checked": False, "international_checked": False},
        "evidence_refs": [], "current_evidence_count": 0,
        "audit_passed": False, "publish_status": "NOT_ELIGIBLE",
        "external_search_performed": False,
    }


def advance_phase(ledger: dict[str, Any], next_phase: str) -> None:
    current = ledger.get("phase")
    if next_phase not in ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(f"ILLEGAL_PHASE_TRANSITION:{current}->{next_phase}")
    ledger["phase"] = next_phase
    ledger.setdefault("phase_history", []).append(next_phase)


def record_evidence(ledger: dict[str, Any], article_id: str, content_sha256: str,
                    evidence_type: str, direction: str) -> None:
    if direction not in DIRECTIONS:
        raise ValueError("UNKNOWN_EVIDENCE_DIRECTION")
    if evidence_type not in EVIDENCE_TYPES:
        raise ValueError("INVALID_EVIDENCE_TYPE")
    if not article_id or not content_sha256:
        raise ValueError("EVIDENCE_IDENTITY_REQUIRED")
    if any(x.get("article_id") == article_id for x in ledger.get("evidence_refs", [])):
        raise ValueError("DUPLICATE_EVIDENCE_REFERENCE")
    ledger.setdefault("evidence_refs", []).append({
        "article_id": article_id, "content_sha256": content_sha256,
        "evidence_type": evidence_type, "direction": direction,
    })
    ledger["current_evidence_count"] = len(ledger["evidence_refs"])
    row = ledger["directions"][direction]
    row["evidence_count"] += 1


def publish_blockers(ledger: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if ledger.get("schema_version") != 2:
        errors.append("LEDGER_SCHEMA_INVALID")
    if not ledger.get("edition") or not ledger.get("snapshot_sha") or not ledger.get("protocol_sha"):
        errors.append("RUN_IDENTITY_INCOMPLETE")
    if ledger.get("phase") != "AUDIT":
        errors.append("AUDIT_PHASE_NOT_REACHED")
    if ledger.get("phase_history") != list(PHASES[:PHASES.index("AUDIT") + 1]):
        errors.append("PHASE_HISTORY_INVALID")
    if ledger.get("audit_passed") is not True:
        errors.append("FINAL_AUDIT_NOT_PASSED")
    if ledger.get("external_search_performed") is not False:
        errors.append("EXTERNAL_SEARCH_PROHIBITED")
    evidence = ledger.get("evidence_refs", [])
    ids = [x.get("article_id") for x in evidence if isinstance(x, dict)]
    if len(ids) != len(set(ids)):
        errors.append("DUPLICATE_EVIDENCE_REFERENCE")
    if ledger.get("current_evidence_count") != len(evidence):
        errors.append("EVIDENCE_COUNT_MISMATCH")
    if not evidence:
        errors.append("NO_CURRENT_SNAPSHOT_EVIDENCE")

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
        if key in TOPIC_DIRECTIONS and status in {"COMPLETED", "NO_NEW"}:
            full_text_refs = [x for x in evidence if isinstance(x, dict)
                              and x.get("direction") == key and x.get("evidence_type") == "FULL_TEXT"]
            if not full_text_refs:
                errors.append(f"TOPIC_STATUS_WITHOUT_FULL_TEXT:{key}")
        if status == "BLOCKED":
            if not row.get("block_reason") or not row.get("collection_refs"):
                errors.append(f"BLOCKED_WITHOUT_COLLECTION_DIAGNOSTICS:{key}")
        if key in TOPIC_DIRECTIONS and row.get("screening_complete") is not True:
            errors.append(f"SCREENING_INCOMPLETE:{key}")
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
    state = new_ledger({"date": "2026-12-12", "session": "evening"}, "snapshot", "protocol")
    assert not can_publish(state)
    try:
        advance_phase(state, "RESEARCH")
    except ValueError:
        pass
    else:
        raise AssertionError("phase skip accepted")
    for phase in PHASES[1:-1]:
        advance_phase(state, phase)
    for key, row in state["directions"].items():
        row.update(status="COMPLETED", screening_complete=True, finding="reviewed")
        record_evidence(state, f"article-{key}", f"sha-{key}",
                        "MARKET_DATA" if key == "markets" else "CALENDAR_DATA" if key == "calendar" else "FULL_TEXT", key)
    state["calendar_coverage"] = {"china_checked": True, "international_checked": True}
    state["audit_passed"] = True
    assert can_publish(state), publish_blockers(state)
    state["external_search_performed"] = True
    assert "EXTERNAL_SEARCH_PROHIBITED" in publish_blockers(state)
    state["external_search_performed"] = False
    state["directions"]["macro_intl"].update(status="BLOCKED", block_reason="No article body captured",
                                               collection_refs=["bbc_world_rss:HTTP_403"])
    assert "BLOCKED_WITHOUT_COLLECTION_DIAGNOSTICS:macro_intl" not in publish_blockers(state)
    state["directions"]["tech_cn"].update(status="BLOCKED", block_reason=None, collection_refs=[])
    assert "BLOCKED_WITHOUT_COLLECTION_DIAGNOSTICS:tech_cn" in publish_blockers(state)
    try:
        record_evidence(state, "article-markets", "sha", "MARKET_DATA", "markets")
    except ValueError as exc:
        assert str(exc) == "DUPLICATE_EVIDENCE_REFERENCE"
    else:
        raise AssertionError("duplicate evidence accepted")
    print("Pre-collected global digest state-machine checks passed")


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
