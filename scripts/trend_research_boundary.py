#!/usr/bin/env python3
"""Separate active research input from the immutable publication baseline.

Only previously terminal industry rows are removed, never a live D1/D2/D3
review or an independently valid commodity anchor. Git retains the old ledger.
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
            # Do not treat malformed or ambiguous rows as expired.
            if not (stage == "D3" and decision == "NOT_CONFIRMED"
                    and isinstance(verdict_date, str) and verdict_date <= date):
                raise ValueError("inactive industry has no auditable terminal verdict")
            retired.append(row)
            receipt["industries"].append({
                "theme_episode_id": theme["episode_id"],
                "industry_code": row["industry_code"],
                "decision_trade_date": verdict_date,
            })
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


def _mentions(value, excluded):
    if isinstance(value, str):
        return any(term in value for term in excluded)
    if isinstance(value, dict):
        return any(_mentions(v, excluded) for v in value.values())
    if isinstance(value, list):
        return any(_mentions(v, excluded) for v in value)
    return False


def _theme_context(theme, excluded):
    """Keep active theme evidence; discard mixed records tied to retired peers.

    Immutable publication history is restored by the assembler, not by the
    research model. The independently assessed active industry rows remain intact.
    """
    context = copy.deepcopy(theme)
    context.pop("industry_assessments", None)
    if excluded:
        # Remove retired names/codes in evidence and narrative records, without
        # altering the immutable history in the program's baseline.
        for key, value in list(context.items()):
            if key in {"trend_name", "episode_id", "industry_codes", "industry_names"}:
                continue
            if isinstance(value, list):
                context[key] = [v for v in value if not _mentions(v, excluded)]
            elif isinstance(value, dict):
                clean = {k: v for k, v in value.items() if not _mentions(v, excluded)}
                if key == "confirmation_audit":
                    clean["core_industry_codes"] = [
                        c for c in value.get("core_industry_codes", []) if c not in excluded
                    ]
                if key == "surge_followup":
                    clean["sessions"] = [v for v in value.get("sessions", [])
                                         if not _mentions(v, excluded)]
                context[key] = clean
            elif _mentions(value, excluded):
                context.pop(key, None)
    return context


def research_view(registry):
    """Model-facing projection; never return the raw ledger or archive receipt."""
    baseline, _ = active_baseline(registry)
    raw = {t["episode_id"]: t for t in registry["trends"]}
    active_themes, active_industries = [], []
    for theme in baseline["trends"]:
        old = raw[theme["episode_id"]]
        excluded = {v for row in old.get("industry_assessments") or []
                    if not industry_tracking_active(row)
                    for v in (row.get("industry_code"), row.get("industry_name"))
                    if isinstance(v, str) and v}
        active_themes.append(_theme_context(theme, excluded))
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
    if scan.get("sw3_lifecycle_contract") != "SW3_V1":
        raise ValueError("SW3_V1 is required")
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
            for key in ("initial_discovery_basis", "d123_trigger_evidence", "d123_backfill_audit"):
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
    return proposed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--previous-handoff", required=True, type=Path)
    parser.add_argument("--previous-blob-sha", required=True)
    parser.add_argument("--draft", required=True, type=Path)
    parser.add_argument("--proposed-handoff", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--sector-audit", type=Path)
    args = parser.parse_args()
    try:
        from scripts.trend_registry import validate as validate_migrations
        from scripts.validate_trend_publication_pair import validate as validate_pair
    except ModuleNotFoundError:
        from trend_registry import validate as validate_migrations
        from validate_trend_publication_pair import validate as validate_pair

    def load(path):
        return json.loads(path.read_text(encoding="utf-8"))

    try:
        raw = args.previous.read_bytes()
        sha = hashlib.sha1(("blob %d" % len(raw)).encode() + b"\x00" + raw).hexdigest()
        if sha != args.previous_blob_sha:
            raise ValueError("previous registry blob SHA mismatch")
        previous = json.loads(raw)
        errors = validate_pair(previous, load(args.previous_handoff))
        if errors:
            raise ValueError("REGISTRY_BASELINE_UNAVAILABLE: " + "; ".join(errors))
        proposed = assemble(previous, load(args.draft), sha)
        errors = validate_migrations(previous, proposed, sha,
                    snapshot=load(args.snapshot) if args.snapshot else None,
                    sector_audit=load(args.sector_audit) if args.sector_audit else None)
        errors += validate_pair(proposed, load(args.proposed_handoff))
        if errors:
            print(json.dumps({"status": "BLOCKED", "errors": errors}, ensure_ascii=False))
            return 1
        # Write only after both gates pass. Do not print the assembled ledger.
        if args.output.resolve() in {p.resolve() for p in
                (args.previous, args.previous_handoff, args.draft, args.proposed_handoff)}:
            raise ValueError("output must not overwrite input")
        args.output.write_text(json.dumps(proposed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "PASS"}))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
