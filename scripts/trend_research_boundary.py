#!/usr/bin/env python3
"""Separate active research input from the immutable publication baseline.

Terminal rows are excluded; active independent reviews and commodity anchors are retained.
This module does not make market judgments or fabricate review evidence.
"""
import argparse
import copy
import hashlib
import json
import re
from pathlib import Path

try:
    from scripts.industry_lifecycle import (
        industry_recovery_days, industry_review_phase, industry_route_confirmed, industry_tracking_active,
    )
except ModuleNotFoundError:
    from industry_lifecycle import (
        industry_recovery_days, industry_review_phase, industry_route_confirmed, industry_tracking_active,
    )

CONTRACT = "ACTIVE_ONLY_V1"
CONTRACT_FIELD = "active_research_contract"
ARCHIVE_FIELD = "active_baseline_archive"


def frozen_d3_verdict(theme):
    """Reference the closed theme verdict when only its industry tracking ends later."""
    if theme.get("d123_stage") == "D3" and theme.get("d123_decision") == "NOT_CONFIRMED":
        return {key: theme.get(key) for key in (
            "d123_stage", "d123_trigger_trade_date", "d123_decision", "d123_decision_trade_date")}


def terminal_industries(theme, day):
    """Industry verdicts already recorded in the pool before a same-day theme exit."""
    return [row for row in theme.get("industry_assessments") or []
            if industry_review_phase(row) == ("D3", "NOT_CONFIRMED", day)]


def canonical_registry(registry):
    """Copy the ledger, omitting only empty audit slots."""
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


_POSITION_RANK = re.compile(
    r"(?:新开?仓(?:优先(?:榜|级|方向)?)?|新开榜|优先榜)\s*"
    r"(?:(?:排名|排在|排|列|顺位|名次)\s*[:：]?\s*[一二三1-3１-３](?:\s*(?:顺位|名|位))?|"
    r"(?:(?:排名|排在|排|列|顺位|名次)\s*[:：]?\s*)?"
    r"(?:第\s*[一二三1-3１-３](?:\s*(?:顺位|名|位))?|TOP\s*[1-3１-３]|[1-3１-３]名|首位))"
    r"(?=$|[^\w]|的)", re.I)


def _reason_fields(theme, old=None):
    old = old or {}
    for key in ("change_reason", "priority_exclusion_reason"):
        yield theme, key, old
    audit = theme.get("confirmation_audit") or {}
    for key in ("decision_reason", "strongest_counter", "specific_blocker"):
        yield audit, key, old.get("confirmation_audit") or {}
    prior_rows = {row["industry_code"]: row for row in old.get("industry_assessments") or []}
    for row in theme.get("industry_assessments") or []:
        for key in ("market_reason", "benefit_reason"):
            yield row, key, prior_rows.get(row["industry_code"], {})
    history_start = len(old.get("state_history") or [])
    for event in (theme.get("state_history") or [])[history_start:]:
        yield event, "reason", {}


def check_research_reasons(previous, proposed):
    """Check only new research. Prior observations remain immutable."""
    prior = {t["episode_id"]: t for t in previous["trends"]}
    revision = previous["trade_date"] == proposed["trade_date"]
    for theme in proposed["trends"]:
        for record, key, original in _reason_fields(theme, prior.get(theme["episode_id"])):
            value = record.get(key)
            if revision and value == original.get(key):
                continue
            if isinstance(value, str) and _POSITION_RANK.search(value):
                raise ValueError(f"{theme['episode_id']}:manual_priority_rank_in_{key}")


def _theme_context(theme, retired_codes):
    """Filter by structured industry identity, not names in evidence prose.

    Keep shared theme facts and the complete original evidence for active
    industries (including mixed facts). Do not load retired assessment rows.
    """
    context = copy.deepcopy(theme)
    context.pop("industry_assessments", None)
    context.pop("priority_rank", None)
    if theme.get("in_new_position_priority") or not any(
            industry_route_confirmed(row) for row in theme.get("industry_assessments") or []):
        context.pop("priority_exclusion_reason", None)
    for record, key, _ in _reason_fields(context):
        if isinstance(record.get(key), str):
            text = _POSITION_RANK.sub("新仓优先榜", record[key])
            record[key] = re.sub(r"(?<=确认)并列第\s*[一二三1-3１-３](?:名|位|优先)?(?=$|[^\w]|的)", "", text)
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


def industry_review_notes(registry):
    """Flag evidence gaps from the latest close for the next research input only."""
    scan = registry.get("scan_audit") or {}
    gate = scan.get("state_migration_gate") or {}
    day = registry["trade_date"]
    support = {}
    # Revisions replace only the dimensions they address. The same review
    # may contain both support and counter-evidence for a single dimension.
    batches = [gate.get("reviews") or []]
    batches.extend(r.get("changes") or [] for r in scan.get("same_day_revisions") or [])
    for batch in batches:
        for review in batch:
            updates = {}
            for fact in review.get("evidence") or []:
                if fact.get("trade_date") != day or not fact.get("industry_code"):
                    continue
                key = (review["episode_id"], fact["industry_code"], fact["dimension"])
                updates[key] = updates.get(key, False) or fact["direction"] == "SUPPORT"
            support.update(updates)

    notes = {}
    for theme in registry["trends"]:
        for row in theme.get("industry_assessments") or []:
            _, decision, confirmed_on = industry_review_phase(row)
            if decision != "CONFIRMED" or not confirmed_on or confirmed_on >= day:
                continue
            key = (theme["episode_id"], row["industry_code"])
            confirmed = row["market_state"] == "趋势确认"
            history = row["industry_lifecycle"]["episodes"][-1].get("state_history") or []
            if not support.get((*key, "MARKET_STRUCTURE")):
                notes[key] = "缺少当日结构支持" if confirmed else "缺少修复依据"
            elif (confirmed and history and history[-1].get("from") in {"候选趋势", "观察"}
                  and not (support.get((*key, "MARKET_BREADTH")) and support.get((*key, "RELATIVE_STRENGTH")))):
                notes[key] = "重新确认依据不全"
    return notes


def research_view(registry):
    """Model-facing projection; never return the raw ledger or archive receipt."""
    registry = canonical_registry(registry)
    baseline, _ = active_baseline(registry)
    raw = {t["episode_id"]: t for t in registry["trends"]}
    notes = industry_review_notes(registry)
    active_themes, active_industries = [], []
    for theme in baseline["trends"]:
        old = raw[theme["episode_id"]]
        retired_codes = {r["industry_code"] for r in old.get("industry_assessments") or []} - {
            r["industry_code"] for r in theme.get("industry_assessments") or []
        }
        active_themes.append(_theme_context(theme, retired_codes))
        for row in theme.get("industry_assessments") or []:
            stage, decision, day = industry_review_phase(row)
            item = {
                "theme": theme["trend_name"], "theme_episode_id": theme["episode_id"],
                "d123_stage": stage, "d123_decision": decision,
                "d123_decision_trade_date": day, "assessment": copy.deepcopy(row),
            }
            days = industry_recovery_days(row)
            if days:
                item["recovery_days"] = days
            note = notes.get((theme["episode_id"], row["industry_code"]))
            if note:
                item["review_note"] = note
            active_industries.append(item)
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
    """Carry forward immutable records for a new close or a same-day revision."""
    if draft.get("trade_date") == previous["trade_date"]:
        proposed = canonical_registry(draft)
        revisions = proposed["scan_audit"].get("same_day_revisions") or []
        exits = revisions[-1].get("exits") if revisions else None
        if exits:
            # Earlier revisions are immutable. Carry only newly displaced verdicts.
            prior = {t["episode_id"]: t for t in canonical_registry(previous)["trends"]}
            for review in exits:
                closed = terminal_industries(prior.get(review.get("episode_id"), {}), previous["trade_date"])
                if closed:
                    review.setdefault("industry_assessments", closed)
        return proposed

    baseline, receipt = active_baseline(previous)
    old = {t["episode_id"]: t for t in baseline["trends"]}
    proposed = copy.deepcopy(draft)
    day = proposed["trade_date"]
    if day < previous["trade_date"]:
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
        verdict = frozen_d3_verdict(prior)
        if verdict and review.get("exit_reason_code") == "D3_NOT_CONFIRMED":
            review.setdefault("d123_final_audit", verdict)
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
        from scripts import trend_health, trend_priority
        from scripts.trend_registry import validate as validate_migrations
        from scripts.validate_trend_publication_pair import build_handoff, validate as validate_pair
    except ModuleNotFoundError:
        import trend_health, trend_priority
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
        proposed = assemble(previous, draft, sha)
        sector = load(args.sector_audit or Path(trend_health.AUDIT_PATH))
        errors = validate_migrations(previous, proposed, sha,
                    snapshot=load(args.snapshot) if args.snapshot else None,
                    sector_audit=sector)
        if errors:
            print(json.dumps({"status": "BLOCKED", "errors": errors}, ensure_ascii=False))
            return 1
        health = trend_health.prepare(proposed, sector,
                                      args.previous_health, previous_day=previous["trade_date"])
        trend_priority.rank_selected(proposed, health, sector)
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
