#!/usr/bin/env python3
"""Separate active research input from the immutable publication baseline.

Terminal rows are excluded; active independent reviews and commodity anchors are retained.
This module does not make market judgments or fabricate review evidence.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path

try:
    from scripts.industry_lifecycle import industry_review_phase, industry_tracking_active
except ModuleNotFoundError:
    from industry_lifecycle import industry_review_phase, industry_tracking_active

CONTRACT = "ACTIVE_ONLY_V1"
CONTRACT_FIELD = "active_research_contract"
ARCHIVE_FIELD = "active_baseline_archive"


# Shared schema for the active research view and the assembled theme records.
# Keep the complete nested evidence and audit structures for validation.
THEME_FIELDS = frozenset({
    "episode_id", "trend_name", "first_seen_trade_date", "last_verified_trade_date",
    "trend_state", "market_state", "trend_basis", "commodity_anchor", "lifecycle_status",
    "industry_codes", "industry_names", "industry_assessments",
    "supporting_evidence", "contrary_evidence", "confirmation_audit", "change_reason",
    "initial_discovery_basis", "discovery_source", "d123_trigger_evidence",
    "d123_trigger_trade_date", "d123_stage", "d123_decision", "d123_decision_trade_date",
    "surge_followup", "state_history", "in_new_position_priority", "priority_rank",
    "priority_exclusion_reason", "backfill_audit", "d123_backfill_audit",
})


def canonical_registry(registry):
    """Project the formal theme schema on a copy of the source ledger."""
    result = copy.deepcopy(registry)

    def omit_empty(record):
        if isinstance(record, dict):
            for field in ("backfill_audit", "d123_backfill_audit"):
                if field in record and record[field] is None:
                    del record[field]

    if not isinstance(result.get("trends"), list):
        return result
    for theme in result["trends"]:
        if not isinstance(theme, dict):
            continue
        for field in theme.keys() - THEME_FIELDS:
            del theme[field]
        omit_empty(theme)
        rows = theme.get("industry_assessments")
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            life = row.get("industry_lifecycle")
            if not isinstance(life, dict) or not isinstance(life.get("episodes"), list):
                continue
            for episode in life["episodes"]:
                omit_empty(episode)
    return result


def active_baseline(registry):
    """Return a deterministic effective baseline and a machine-only audit receipt."""
    result = copy.deepcopy(registry)
    result["trends"] = []
    receipt = {"themes": [], "industries": []}
    date = registry["trade_date"]
    for theme in registry["trends"]:
        rows = theme.get("industry_assessments") or []
        active, retired = [], []
        for row in rows:
            if industry_tracking_active(row):
                active.append(row)
                continue
            stage, decision, verdict_date = industry_review_phase(row)
            if not (
                    stage == "D3" and decision == "NOT_CONFIRMED"
                    and isinstance(verdict_date, str) and verdict_date <= date):
                raise ValueError("inactive industry has no auditable terminal verdict")
            retired.append(row)
            record = {
                "theme_episode_id": theme["episode_id"],
                "industry_code": row["industry_code"],
                "decision_trade_date": verdict_date,
            }
            receipt["industries"].append(record)
        # A pending theme or an independent commodity anchor is itself a live
        # research object; an unmapped first observation is not an expired row.
        theme_pending = (theme.get("d123_decision") == "PENDING"
                         and theme.get("d123_stage") in {"D1", "D2"})
        if (rows and not active and theme.get("trend_basis", "A_SHARE") == "A_SHARE"
                and not theme_pending):
            receipt["themes"].append(theme["episode_id"])
            continue
        current = copy.deepcopy(theme)
        if retired:
            removed = {r["industry_code"] for r in retired}
            codes, names = theme.get("industry_codes") or [], theme.get("industry_names") or []
            if len(codes) != len(names):
                raise ValueError("previous industry identity lists do not match")
            pairs = [(c, n) for c, n in zip(codes, names) if c not in removed]
            current["industry_codes"] = [c for c, _ in pairs]
            current["industry_names"] = [n for _, n in pairs]
            current["industry_assessments"] = copy.deepcopy(active)
        result["trends"].append(current)
    return result, receipt


def _theme_context(theme, retired_codes):
    """Filter by structured industry identity, not names in evidence prose.

    Keep shared theme facts and the complete original evidence for active
    industries (including mixed facts). Do not load retired assessment rows.
    """
    context = copy.deepcopy(theme)
    context.pop("industry_assessments", None)
    for field in ("supporting_evidence", "contrary_evidence"):
        if isinstance(context.get(field), list):
            context[field] = [
                e for e in context[field] if not isinstance(e, dict)
                or e.get("industry_code") not in retired_codes
            ]
    audit = context.get("confirmation_audit")
    if isinstance(audit, dict) and isinstance(audit.get("core_industry_codes"), list):
        audit["core_industry_codes"] = [
            c for c in audit["core_industry_codes"] if c not in retired_codes
        ]
    return context

def research_view(registry):
    """Model-facing projection; never return the raw ledger or archive receipt."""
    registry = canonical_registry(registry)
    baseline, _ = active_baseline(registry)
    raw = {t["episode_id"]: t for t in registry["trends"]}
    active_themes, active_industries = [], []
    for theme in baseline["trends"]:
        old = raw[theme["episode_id"]]
        retired_codes = {r["industry_code"] for r in old.get("industry_assessments") or []} - {
            r["industry_code"] for r in theme.get("industry_assessments") or []
        }
        active_themes.append(_theme_context(theme, retired_codes))
        for row in theme.get("industry_assessments") or []:
            stage, decision, day = industry_review_phase(row)
            active_industries.append({
                "theme": theme["trend_name"], "theme_episode_id": theme["episode_id"],
                "d123_stage": stage, "d123_decision": decision,
                "d123_decision_trade_date": day, "assessment": copy.deepcopy(row),
            })
    return {"trade_date": registry["trade_date"], "active_themes": active_themes,
            "active_industries": active_industries}


def _append_surge(prior, current, day):
    if not isinstance(current, dict) or "sessions" in current:
        raise ValueError("pending surge must use sessions_append")
    tail = current.pop("sessions_append", None)
    if (not isinstance(tail, list) or len(tail) != 1
            or not isinstance(tail[0], dict) or tail[0].get("trade_date") != day):
        raise ValueError("pending surge requires one current-day session")
    current["sessions"] = copy.deepcopy(prior["sessions"]) + tail
    current["trigger_trade_date"] = prior["trigger_trade_date"]


def assemble(previous, draft, source_sha):
    """Assemble a cross-day proposal without asking the model to copy old records."""
    baseline, receipt = active_baseline(previous)
    old = {t["episode_id"]: t for t in baseline["trends"]}
    proposed = copy.deepcopy(draft)
    day = proposed["trade_date"]
    if day <= previous["trade_date"]:
        raise ValueError("active research assembly requires a new close")
    scan = proposed["scan_audit"]
    if ((previous.get("scan_audit") or {}).get("sw3_lifecycle_contract") != "SW3_V1"
            or (previous.get("scan_audit") or {}).get(CONTRACT_FIELD) != CONTRACT):
        raise ValueError("previous registry lacks the active industry contract")
    scan["sw3_lifecycle_contract"] = "SW3_V1"
    scan[CONTRACT_FIELD] = CONTRACT
    gate = scan["state_migration_gate"]
    for key, value in (("mode", "full_close"),
                       ("previous_registry_trade_date", previous["trade_date"]),
                       ("current_trade_date", day), ("previous_registry_blob_sha", source_sha)):
        if key in gate and gate[key] != value:
            raise ValueError("draft baseline metadata mismatch: " + key)
        gate[key] = value
    gate[ARCHIVE_FIELD] = receipt
    proposed.pop("invalidated_history", None)
    for theme in proposed["trends"]:
        prior = old.get(theme["episode_id"])
        if prior is None:
            if "state_history_append" in theme:
                raise ValueError("new theme requires its own state_history")
            continue
        if "state_history" in theme:
            raise ValueError("continued theme must use state_history_append")
        tail = theme.pop("state_history_append", [])
        if not isinstance(tail, list) or any(
                not isinstance(e, dict) or e.get("trade_date") != day for e in tail):
            raise ValueError("state_history_append must contain current-day events")
        theme["state_history"] = copy.deepcopy(prior["state_history"]) + tail
        if prior.get("d123_stage") is not None:
            for key in ("initial_discovery_basis", "d123_trigger_evidence"):
                if key in theme and theme[key] != prior.get(key):
                    raise ValueError("immutable theme field changed: " + key)
                if key in prior:
                    theme[key] = copy.deepcopy(prior[key])
        prior_surge = prior.get("surge_followup")
        if prior_surge is not None:
            if prior_surge.get("decision") in {"CONFIRMED", "NOT_CONFIRMED"}:
                if theme.get("surge_followup") not in (None, prior_surge):
                    raise ValueError("final surge decision cannot be rewritten")
                theme["surge_followup"] = copy.deepcopy(prior_surge)
            else:
                _append_surge(prior_surge, theme.get("surge_followup"), day)
    for review in gate.get("exits", []):
        prior = old.get(review.get("episode_id")) or {}
        surge = prior.get("surge_followup") or {}
        final = review.get("d123_final_audit")
        if (review.get("exit_reason_code") == "D3_NOT_CONFIRMED"
                and surge.get("decision") == "PENDING" and isinstance(final, dict)):
            _append_surge(surge, final.get("surge_followup"), day)
    return canonical_registry(proposed)


def publication_handoff_bytes(handoff, previous_raw):
    """Retain exact upstream bytes on a same-day revision with unchanged handoff content."""
    previous = json.loads(previous_raw)
    if (handoff["trade_date"] == previous.get("trade_date")
            and {**handoff, "generated_at": previous.get("generated_at")} == previous):
        return previous_raw
    return (json.dumps(handoff, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--previous-handoff", required=True, type=Path)
    parser.add_argument("--previous-blob-sha", required=True)
    parser.add_argument("--draft", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--handoff-output", required=True, type=Path)
    parser.add_argument("--previous-health", required=True, type=Path)
    parser.add_argument("--health-output", required=True, type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--sector-audit", type=Path)
    args = parser.parse_args()
    try:
        from scripts import trend_health
        from scripts.trend_registry import validate as validate_migrations
        from scripts.validate_trend_publication_pair import build_handoff, validate as validate_pair
    except ModuleNotFoundError:
        import trend_health
        from trend_registry import validate as validate_migrations
        from validate_trend_publication_pair import build_handoff, validate as validate_pair

    def load(path):
        return json.loads(path.read_text(encoding="utf-8"))

    try:
        raw = args.previous.read_bytes()
        sha = hashlib.sha1(("blob %d" % len(raw)).encode() + b"\x00" + raw).hexdigest()
        if sha != args.previous_blob_sha:
            raise ValueError("previous registry blob SHA mismatch")
        previous = json.loads(raw)
        previous_handoff_raw = args.previous_handoff.read_bytes()
        errors = validate_pair(previous, json.loads(previous_handoff_raw))
        if errors:
            raise ValueError("REGISTRY_BASELINE_UNAVAILABLE: " + "; ".join(errors))
        draft = load(args.draft)
        # Same-day corrections use the existing full-ledger revision contract;
        # cross-day drafts retain the existing incremental assembly contract.
        proposed = (canonical_registry(draft) if draft.get("trade_date") == previous["trade_date"]
                    else assemble(previous, draft, sha))
        errors = validate_migrations(previous, proposed, sha,
                    snapshot=load(args.snapshot) if args.snapshot else None,
                    sector_audit=load(args.sector_audit) if args.sector_audit else None)
        if errors:
            print(json.dumps({"status": "BLOCKED", "errors": errors}, ensure_ascii=False))
            return 1
        # Industry selection is fixed. Compute once, then project the same observations.
        health = trend_health.prepare(proposed, args.sector_audit or trend_health.AUDIT_PATH,
                                      args.previous_health, previous_day=previous["trade_date"])
        handoff_raw = publication_handoff_bytes(build_handoff(proposed, health), previous_handoff_raw)
        errors = validate_pair(proposed, json.loads(handoff_raw), health)
        if errors:
            print(json.dumps({"status": "BLOCKED", "errors": errors}, ensure_ascii=False))
            return 1
        # Write only after both gates pass. Do not print the assembled ledger.
        inputs = {p.resolve() for p in
                  (args.previous, args.previous_handoff, args.previous_health, args.draft, args.snapshot,
                   args.sector_audit or Path(trend_health.AUDIT_PATH))
                  if p is not None}
        outputs = {args.output.resolve(), args.handoff_output.resolve(), args.health_output.resolve()}
        if len(outputs) != 3 or outputs & inputs:
            raise ValueError("outputs must be distinct and must not overwrite inputs")
        args.output.write_text(json.dumps(proposed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        args.health_output.write_text(json.dumps(health, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        args.handoff_output.write_bytes(handoff_raw)
        print(json.dumps({"status": "PASS"}))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
