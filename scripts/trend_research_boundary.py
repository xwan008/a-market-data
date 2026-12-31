#!/usr/bin/env python3
"""Separate active research input from the immutable publication baseline.

Each direction is a research grouping of live SW3 episodes.
This module does not make market judgments or fabricate review evidence.
"""
import argparse
import copy
import hashlib
import json
import re
from pathlib import Path
from statistics import median

try:
    from scripts.industry_lifecycle import (
        CONFIRMATION_DIMENSIONS, confirmation_quote, industry_repair_dates,
        industry_expiry_date, industry_review_phase, industry_route_confirmed, industry_tracking_active,
    )
except ModuleNotFoundError:
    from industry_lifecycle import (
        CONFIRMATION_DIMENSIONS, confirmation_quote, industry_repair_dates,
        industry_expiry_date, industry_review_phase, industry_route_confirmed, industry_tracking_active,
    )

CONTRACT = "ACTIVE_ONLY_V1"
CONTRACT_FIELD = "active_research_contract"
ARCHIVE_FIELD = "active_baseline_archive"
ENVIRONMENT = ("market_environment", "market_environment_reason", "market_environment_source")
EVIDENCE = {"supporting_evidence": "SUPPORT", "contrary_evidence": "COUNTER"}


# Old publications are immutable. Only the next full close writes the new schema.
THEME_MARKET_FIELDS = {
    "market_state", "state_history", "state_history_append", "initial_discovery_basis",
    "d123_stage", "d123_trigger_trade_date", "d123_trigger_evidence", "d123_decision",
    "d123_decision_trade_date", "surge_followup", "d123_backfill_audit", "backfill_audit",
}
DECISION_FIELDS = {"decision_state", "specific_blocker", "first_sufficient_evidence_trade_date",
                   "core_industry_codes", "discovery_basis"}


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
            verdict_date = industry_expiry_date(row)
            if not isinstance(verdict_date, str) or verdict_date > date:
                raise ValueError("inactive industry has no auditable terminal verdict")
            retired.append(row)
            record = {
                "theme_episode_id": theme["episode_id"],
                "industry_code": row["industry_code"],
                "decision_trade_date": verdict_date,
            }
            receipt["industries"].append(record)
        if not active:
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


# Mask prior positions in the read-only research view. Prose never assigns a rank.
_POSITION_RANK = re.compile(
    r"(?:新开?仓(?:优先(?:榜|级|方向)?)?|新开榜|优先榜)\s*"
    r"(?:(?:排名|排在|排|列|顺位|名次)\s*[:：]?\s*[一二三1-3１-３](?:\s*(?:顺位|名|位))?|"
    r"(?:(?:排名|排在|排|列|顺位|名次)\s*[:：]?\s*)?"
    r"(?:第\s*[一二三1-3１-３](?:\s*(?:顺位|名|位))?|TOP\s*[1-3１-３]|[1-3１-３]名|首位))"
    r"(?=$|[^\w]|的)", re.I)


def _theme_context(theme):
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
    audit = context.get("confirmation_audit") or {}
    for record, keys in ((context, ("change_reason", "priority_exclusion_reason")),
                         (audit, ("decision_reason", "strongest_counter"))):
        for key in keys:
            if isinstance(record.get(key), str):
                text = _POSITION_RANK.sub("新仓优先榜", record[key])
                record[key] = re.sub(r"(?<=确认)并列第\s*[一二三1-3１-３](?:名|位|优先)?(?=$|[^\w]|的)", "", text)
    active = {r["industry_code"] for r in theme["industry_assessments"]}
    for field in EVIDENCE:
        if isinstance(context.get(field), list):
            context[field] = [e for e in context[field] if not isinstance(e, dict)
                              or not e.get("industry_code") or e["industry_code"] in active]
    for field in THEME_MARKET_FIELDS:
        context.pop(field, None)
    for field in DECISION_FIELDS:
        audit.pop(field, None)
    if isinstance(audit.get("commodity_price_review"), dict):
        audit["commodity_price_review"].pop("market_blockers", None)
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
                notes[key] = "缺少当日结构支持" if confirmed else "未单列当日结构支持，复核剩余支撑"
            elif (confirmed and history and history[-1].get("from") in {"候选趋势", "观察"}
                  and not (support.get((*key, "MARKET_BREADTH")) and support.get((*key, "RELATIVE_STRENGTH")))):
                notes[key] = "重新确认依据不全"
    return notes


def member_review(header, industry, trade_date, industry_code, codes, *, exclude=(), levels=None):
    """Read only the two objective JSONL lines. The researcher chooses the sample and levels."""
    dates = header["dates"]
    if (header["trade_date"] != trade_date or not dates or dates[-1] != trade_date
            or dates != sorted(set(dates)) or industry["industry_id"] != "industry:" + industry_code):
        raise ValueError("member date or industry mismatch")
    sample = list(dict.fromkeys(codes))
    excluded = set(exclude)
    if not excluded.issubset(sample):
        raise ValueError("excluded stock outside the selected sample")
    stocks = {}
    for code, name, days in industry["members"]:
        if code not in sample:
            continue
        if code in stocks or len(days) != len(dates):
            raise ValueError(f"{code}: ambiguous member series")
        stocks[code] = (name, [dict(zip(header["day_columns"], d, strict=True)) for d in days])

    def compare(close, value, label):
        if close is None or value is None:
            return label + "待核"
        return ("高于" if close > value else "低于" if close < value else "持平") + label + str(value)

    def summary(rows):
        def values(key):
            return [r[key] for r in rows if r[key] is not None]

        moves = values("return_pct")
        excess = values("excess_vs_market_pct")
        volumes = values("volume_ratio_20d")
        ranges = [r for r in rows if None not in (r["close"], r["prior_high"], r["prior_low"])]
        return {"advancing_count": sum(v > 0 for v in moves), "return_sample_size": len(moves),
                "prior_range_sample_size": len(ranges),
                "close_above_prior_day_high_count": sum(r["close"] > r["prior_high"] for r in ranges),
                "close_below_prior_day_low_count": sum(r["close"] < r["prior_low"] for r in ranges),
                "median_excess_pct": median(excess) if excess else None, "excess_sample_size": len(excess),
                "median_volume_ratio": median(volumes) if volumes else None, "volume_sample_size": len(volumes)}

    result = []
    for i, day in enumerate(dates):
        facts = {}
        for code in sample:
            if code not in stocks:
                continue
            name, series = stocks[code]
            row = series[i]
            close = row["close"]
            quote = f"{name or ''}({code})" + (f"收{close}" if close is not None else "收盘待核")
            comparisons = [compare(close, row["prior_high"], "昨高"), compare(close, row["prior_low"], "昨低")]
            if i == len(dates) - 1 and code in (levels or {}):
                date, field = levels[code]
                label = {"high": "高", "low": "低", "close": "收"}[field]
                # The next session stores the actual previous high/low. Never cross a gap.
                level = None
                if date in dates[:-1]:
                    j = dates.index(date)
                    level = series[j]["close"] if field == "close" else series[j+1]["prior_" + field]
                comparisons.append(compare(close, level, date + label))
            facts[code] = dict(row, quote=quote + "，" + "、".join(comparisons))
        entry = {"trade_date": day, "facts": facts, "sample": summary(list(facts.values()))}
        if excluded:
            entry["remaining"] = summary([v for k, v in facts.items() if k not in excluded])
        result.append(entry)
    return {"codes": sample, "missing_codes": [c for c in sample if c not in stocks],
            "excluded": sorted(excluded), "series": result}


def research_view(registry):
    """Model-facing projection; never return the raw ledger or archive receipt."""
    registry = canonical_registry(registry)
    baseline, _ = active_baseline(registry)
    notes = industry_review_notes(registry)
    active_themes, active_industries = [], []
    for theme in baseline["trends"]:
        active_themes.append(_theme_context(theme))
        for row in theme.get("industry_assessments") or []:
            stage, decision, day = industry_review_phase(row)
            item = {
                "theme": theme["trend_name"], "theme_episode_id": theme["episode_id"],
                "d123_stage": stage, "d123_decision": decision,
                "d123_decision_trade_date": day, "assessment": copy.deepcopy(row),
            }
            # Keep the last explicitly confirmed cohort through a downgrade or repair.
            history = row["industry_lifecycle"]["episodes"][-1].get("state_history") or []
            for event in reversed(history):
                if event.get("to") == "趋势确认" and "core_codes" in event:
                    codes = event["core_codes"]
                    if isinstance(codes, list) and codes and all(
                            isinstance(c, str) and re.fullmatch("[0-9]{6}", c) for c in codes):
                        item["core_reference"] = {"trade_date": event["trade_date"],
                                                  "codes": list(dict.fromkeys(codes))}
                    break
            note = notes.get((theme["episode_id"], row["industry_code"]))
            if note:
                item["review_note"] = note
            active_industries.append(item)
    return {"trade_date": registry["trade_date"], "active_themes": active_themes,
            "active_industries": active_industries}


def research_brief(view):
    """Condense only the verified, active view. Keep the ledger available for drill-down."""
    brief = copy.deepcopy(view)
    themes = brief["active_themes"]
    audits = [t.get("confirmation_audit") or {} for t in themes]
    if audits and all(k in audits[0] for k in ENVIRONMENT):
        shared = {k: audits[0][k] for k in ENVIRONMENT}
        if all(shared.items() <= a.items() for a in audits):
            brief["market_context"] = shared
            for audit in audits:
                for k in ENVIRONMENT:
                    del audit[k]
    for theme, audit in zip(themes, audits):
        if theme.get("change_reason") == audit.get("decision_reason"):
            theme.pop("change_reason", None)
        for field in EVIDENCE:
            if field in theme:
                theme[field] = [e for e in theme[field] if not isinstance(e, dict)
                                or e.get("dimension") not in CONFIRMATION_DIMENSIONS
                                or e.get("trade_date") == brief["trade_date"]]
    by_theme = {t["episode_id"]: t for t in themes}
    for item in brief["active_industries"]:
        row = item["assessment"]
        item["repair_dates"] = industry_repair_dates(row)
        ep, = row.pop("industry_lifecycle")["episodes"]
        item["episode_id"] = ep["episode_id"]
        item["initial_discovery_basis"] = ep["initial_discovery_basis"]
        # Use the same final event for each day's state and reason, including revisions.
        daily = {event["trade_date"]: event for event in ep["state_history"]}
        item["state_by_date"] = {day: event["to"] for day, event in daily.items()}
        reasons = {day: event["reason"] for day, event in daily.items() if event.get("reason")}
        if reasons.get(brief["trade_date"]) == row.get("market_reason"):
            reasons.pop(brief["trade_date"], None)
        if reasons:
            item["reason_by_date"] = reasons

        # The first verdict stays frozen through downgrades and repairs.
        if item["d123_decision"] == "CONFIRMED":
            item["confirmation_evidence"] = ep["confirmation_evidence"]
            if "confirmation_quote" in ep:
                item["confirmation_quote"] = ep["confirmation_quote"]
            # Keep exact matches once, next to the industry they confirmed.
            theme = by_theme[item["theme_episode_id"]]
            for field in EVIDENCE:
                if field in theme:
                    theme[field] = [fact for fact in theme[field]
                                    if fact not in item["confirmation_evidence"]]
    return brief


def _compact_dispositions(scan):
    """Keep sourced facts intact. Omit only verbatim repeats within a single new decision."""
    for item in scan.get("candidate_disposition_audit") or []:
        if not isinstance(item, dict):
            continue
        seen = {e["finding"] for e in item.get("supporting_evidence") or []
                if isinstance(e, dict) and isinstance(e.get("finding"), str)}
        for key in ("decisive_reason", "recheck_trigger", "missing_evidence",
                    "market_assessment", "industry_assessment"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                if value in seen:
                    del item[key]
                else:
                    seen.add(value)


def _expand_close(baseline, proposed):
    """Resolve draft shorthand only against the active, SHA-bound previous close."""
    scan = proposed["scan_audit"]
    shared = scan.pop("market_context", None)
    if shared is not None and (not isinstance(shared, dict) or set(shared) != set(ENVIRONMENT)):
        raise ValueError("incomplete shared market context")
    reviews = {r["episode_id"]: r["evidence"] for r in scan["state_migration_gate"].get("reviews", [])}
    previous = {t["episode_id"]: t for t in baseline["trends"]}
    industries = {r["industry_code"]: r for t in previous.values() for r in t["industry_assessments"]}
    for theme in proposed["trends"]:
        eid = theme["episode_id"]
        if shared:
            audit = theme["confirmation_audit"]
            for k, value in shared.items():
                if audit.setdefault(k, value) != value:
                    raise ValueError(f"{eid}:conflicting_market_context")
        if eid in previous:
            # Reviews already contain the day's additions. Keep original dates and sources.
            prior = previous[eid]
            for field, direction in EVIDENCE.items():
                if field in theme:
                    continue
                facts = copy.deepcopy(prior.get(field, []))
                for fact in reviews[eid]:
                    if fact["direction"] == direction and fact not in facts:
                        facts.append(copy.deepcopy(fact))
                theme[field] = facts
        for row in theme["industry_assessments"]:
            episodes = row["industry_lifecycle"]["episodes"]
            ep, = episodes
            if "state_history_append" not in ep:
                continue
            code = row["industry_code"]
            prior = industries.get(code)
            if prior is None or "state_history" in ep:
                raise ValueError(f"{code}:invalid_history_append")
            old, = prior["industry_lifecycle"]["episodes"]
            if ep["episode_id"] != old["episode_id"]:
                raise ValueError(f"{code}:industry_episode_identity_rewritten")
            event = {"trade_date": proposed["trade_date"], "from": prior["market_state"],
                     "to": row["market_state"], "event": "daily_review", "reason": row["market_reason"],
                     **ep.pop("state_history_append")}
            # Pass explicit fields through to migration validation. Never repair a conflict.
            episodes[0] = {**copy.deepcopy(old), **ep}
            episodes[0]["state_history"].append(event)


def bind_confirmation_quotes(proposed, sector):
    """One objective snapshot per fresh verdict. Never supply a judgment or a missing fact."""
    day = proposed["trade_date"]
    sectors = {s["id"]: s for s in sector["sectors"]}
    revisions = proposed["scan_audit"].get("same_day_revisions")
    changed = {r["episode_id"] for r in revisions[-1]["changes"]} if revisions else None
    for theme in proposed["trends"]:
        if changed is not None and theme["episode_id"] not in changed:
            continue
        for row in theme["industry_assessments"]:
            ep, = row["industry_lifecycle"]["episodes"]
            if (ep.get("d123_decision") != "CONFIRMED" or ep.get("d123_decision_trade_date") != day
                    or ep.get("confirmation_quote") is not None):
                continue
            code = row["industry_code"]
            series = sectors.get("industry:" + code, {}).get("daily_structure", {}).get("series")
            if series and series[-1].get("trade_date") == day:
                ep["confirmation_quote"] = confirmation_quote(code, series[-1])


def assemble(previous, draft, source_sha):
    """Assemble a cross-day proposal without asking the model to copy old records."""
    baseline, receipt = active_baseline(previous)
    proposed = copy.deepcopy(draft)
    proposed["schema_version"] = 3
    day = proposed["trade_date"]
    if day <= previous["trade_date"]:
        raise ValueError("active research assembly requires a new close")
    scan = proposed["scan_audit"]
    directions = scan.get("independent_discovery_by_direction")
    if isinstance(directions, dict):
        scan["independent_discovery_count"] = len(directions)
    _compact_dispositions(scan)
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
    _expand_close(baseline, proposed)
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
        from scripts.trend_registry import review_warnings, validate as validate_migrations
        from scripts.validate_trend_publication_pair import build_handoff, validate as validate_pair
    except ModuleNotFoundError:
        import trend_health, trend_priority
        from trend_registry import review_warnings, validate as validate_migrations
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
        # cross-day drafts are bound to the effective baseline and its archive receipt.
        proposed = (canonical_registry(draft) if draft.get("trade_date") == previous["trade_date"]
                    else assemble(previous, draft, sha))
        sector = load(args.sector_audit or Path(trend_health.AUDIT_PATH))
        bind_confirmation_quotes(proposed, sector)
        errors = validate_migrations(previous, proposed, sha,
                    snapshot=load(args.snapshot) if args.snapshot else None,
                    sector_audit=sector)
        if errors:
            print(json.dumps({"status": "BLOCKED", "errors": errors}, ensure_ascii=False))
            return 1
        health = trend_health.prepare(proposed, sector, args.previous_health,
                                      previous_day=previous["trade_date"],
                                      previous_registry_version=previous["schema_version"])
        trend_priority.rank_selected(proposed, health, sector)
        handoff_raw = publication_handoff_bytes(build_handoff(proposed, health), previous_handoff_raw)
        errors = validate_pair(proposed, json.loads(handoff_raw), health)
        if errors:
            print(json.dumps({"status": "BLOCKED", "errors": errors}, ensure_ascii=False))
            return 1
        warnings = review_warnings(proposed)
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
        print(json.dumps({"status": "PASS", **({"warnings": warnings} if warnings else {})}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        print(json.dumps({"status": "BLOCKED", "errors": [str(exc)]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
