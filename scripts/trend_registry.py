#!/usr/bin/env python3
"""Active trend continuity and evidence-backed exit validation."""
import json
import re
from datetime import datetime, timezone, timedelta

try:
    from scripts.auxiliary_evidence import audit_industries, valid_shortlist
    from scripts.trend_health import AUDIT_PATH
    from scripts.trend_priority import selection_error
    from scripts.industry_lifecycle import (
        DAY, SOURCE, MEMBER_LINE_PREFIX, CONFIRMATION_DIMENSIONS, confirmation_market_errors,
        index_industries, industry_review_phase,
        industry_expiry_date, industry_tracking_active, has_text, valid_evidence_fields, validate_industry_lifecycle,
    )
    from scripts.trend_research_boundary import (
        CONTRACT as ACTIVE_RESEARCH_CONTRACT, CONTRACT_FIELD, ARCHIVE_FIELD,
        active_baseline, canonical_registry, THEME_MARKET_FIELDS, DECISION_FIELDS,
    )
except ModuleNotFoundError:
    from auxiliary_evidence import audit_industries, valid_shortlist
    from trend_health import AUDIT_PATH
    from trend_priority import selection_error
    from industry_lifecycle import (
        DAY, SOURCE, MEMBER_LINE_PREFIX, CONFIRMATION_DIMENSIONS, confirmation_market_errors,
        index_industries, industry_review_phase,
        industry_expiry_date, industry_tracking_active, has_text, valid_evidence_fields, validate_industry_lifecycle,
    )
    from trend_research_boundary import (
        CONTRACT as ACTIVE_RESEARCH_CONTRACT, CONTRACT_FIELD, ARCHIVE_FIELD,
        active_baseline, canonical_registry, THEME_MARKET_FIELDS, DECISION_FIELDS,
    )

T_STATES = {"T0", "T1", "T2", "待核验"}
T_STATE_RANK = {"待核验": 0, "T0": 1, "T1": 2, "T2": 3}
SHA = re.compile(r"^[0-9a-f]{40}$")


def _pseudo_counter_gap(e):
    """Flag a possible gap described as counter-evidence for human/model review."""
    if not isinstance(e, dict) or e.get("direction") != "COUNTER":
        return False
    finding = e.get("finding") or ""
    if not isinstance(finding, str):
        return False
    return (("尚未形成" in finding or "尚缺" in finding or "仍缺" in finding)
            and "闭环" in finding
            and not any(fact in finding for fact in
                        ("同比下降", "环比下降", "价格下跌", "结构破位",
                         "均为负", "跌破", "明显走弱", "库存增加")))


def _positive_only_market_snapshot(finding):
    """Spot a clear all-positive market quote mislabeled as adverse evidence.

    This is an audit-consistency guard, not a trend-confirmation threshold.
    Text describing a real reversal or failed support is left for research.
    """
    if not isinstance(finding, str) or not all(
            x in finding for x in ("当日+", "3日+", "5日+", "量比")):
        return False
    if re.search(r"相对[^；。\n]*?\+\d", finding) is None:
        return False
    volumes = re.findall(r"量比(\d+(?:\.\d+)?)", finding)
    breadths = re.findall(r"广度(\d+(?:\.\d+)?)%", finding)
    adverse = ("但", "然而", "破位", "跌破", "走弱", "转弱", "回落",
               "恶化", "不足", "缩量", "下降", "收缩", "承压",
               "疲弱", "分化", "失效", "回撤", "低于")
    return (bool(volumes and breadths)
            and all(float(v) >= 1 for v in volumes)
            and all(float(b) >= 50 for b in breadths)
            and not any(word in finding for word in adverse))


def _valid_evidence(e, after_day):
    """Verify provenance/shape, not the truth of external market claims."""
    return (valid_evidence_fields(e) and e["trade_date"] <= after_day
            and _valid_window(e))


def _valid_window(e):
    window = e.get("window_trading_days")
    return window is None or (type(window) is int and window > 0)


def review_warnings(book):
    """Wording can prompt a second look, never veto a sourced judgment."""
    day = book["trade_date"]
    notes = {}

    def inspect(eid, facts):
        for fact in facts or []:
            if not isinstance(fact, dict) or fact.get("trade_date") != day or fact.get("direction") != "COUNTER":
                continue
            who = fact.get("industry_code") or eid
            if _pseudo_counter_gap(fact):
                notes[f"{who}:missing_proof_mislabeled_counter"] = None
            if (fact.get("dimension") in CONFIRMATION_DIMENSIONS
                    and _positive_only_market_snapshot(fact.get("finding"))):
                notes[f"{who}:positive_market_snapshot_as_counter"] = None

    scan = book["scan_audit"]
    revisions = scan.get("same_day_revisions") or []
    gate = revisions[-1] if revisions else scan["state_migration_gate"]
    for record in gate.get("changes" if revisions else "reviews", []) + gate.get("exits", []):
        inspect(record["episode_id"], record["evidence"])
    for theme in book["trends"]:
        eid = theme["episode_id"]
        if _positive_only_market_snapshot(theme["confirmation_audit"].get("strongest_counter")):
            notes[f"{eid}:positive_snapshot_as_strongest_counter"] = None
        inspect(eid, theme.get("contrary_evidence"))
        for row in theme["industry_assessments"]:
            inspect(eid, row["industry_lifecycle"]["episodes"][0].get("confirmation_evidence"))
    return list(notes)


SW3_CONTRACT = "SW3_V1"

BEIJING = timezone(timedelta(hours=8))


# Foreign-market price closes are asynchronous with the Beijing 18:30 cutoff.
# Requiring a foreign *same-calendar-day* settlement would systematically
# erase eligible trends. This only verifies shape / point-in-time provenance;
# the research model still has to judge the economic and price evidence.
def _commodity_price_review_errors(item, day):
    episode = item.get("episode_id", "unknown")
    if item.get("trend_basis") != "COMMODITY":
        return []
    errors = []
    audit = item.get("confirmation_audit") or {}
    review = audit.get("commodity_price_review")
    if not isinstance(review, dict):
        return [f"{episode}:commodity_price_review_missing"]

    cutoff = datetime.fromisoformat(day + "T18:30:00+08:00")

    def available(value):
        try:
            moment = datetime.fromisoformat(value)
            return (moment.tzinfo is not None and moment.utcoffset() is not None
                    and moment.astimezone(BEIJING) <= cutoff)
        except (TypeError, ValueError, OverflowError):
            return False

    def sourced(value):
        return isinstance(value, str) and SOURCE.fullmatch(value) is not None

    reference_status = review.get("reference_status")
    reference = review.get("completed_reference")
    if reference_status not in {"AVAILABLE", "UNAVAILABLE"}:
        errors.append(f"{episode}:commodity_reference_status_invalid")
    if reference_status == "AVAILABLE":
        if (not isinstance(reference, dict)
                or not has_text(reference.get("instrument"))
                or not isinstance(reference.get("trade_date"), str)
                or DAY.fullmatch(reference.get("trade_date", "")) is None
                or reference["trade_date"] > day
                or reference.get("price_basis") not in {"SETTLEMENT", "OFFICIAL_CLOSE", "VERIFIED_DAILY_FIX"}
                or not sourced(reference.get("source"))
                or not available(reference.get("available_at"))):
            errors.append(f"{episode}:commodity_completed_reference_invalid")
    elif reference is not None:
        errors.append(f"{episode}:commodity_unavailable_reference_must_be_null")
    elif not has_text(review.get("reference_gap")):
        errors.append(f"{episode}:commodity_reference_gap_missing")
    if review.get("current_session_status") not in {
            "OPEN", "SETTLED", "CLOSED", "HOLIDAY", "UNAVAILABLE"}:
        errors.append(f"{episode}:commodity_current_session_invalid")
    quote = review.get("current_quote")
    if quote is not None and (
            not isinstance(quote, dict)
            or quote.get("price_basis") != "INTRADAY"
            or not available(quote.get("observed_at"))
            or not sourced(quote.get("source"))
            or not has_text(quote.get("finding"))):
        errors.append(f"{episode}:commodity_intraday_quote_invalid")

    structure = review.get("completed_price_structure")
    if not isinstance(structure, dict):
        errors.append(f"{episode}:commodity_completed_structure_missing")
        structure = {}
    if (structure.get("status") not in {"SUPPORTED", "INSUFFICIENT", "COUNTER", "UNVERIFIED"}
            or not has_text(structure.get("finding"))
            or not sourced(structure.get("source"))):
        errors.append(f"{episode}:commodity_completed_structure_invalid")
    sessions = structure.get("completed_sessions")
    if not isinstance(sessions, list):
        errors.append(f"{episode}:commodity_completed_sessions_missing")
        sessions = []
    seen = set()
    for session in sessions:
        if (not isinstance(session, dict)
                or not isinstance(session.get("trade_date"), str)
                or DAY.fullmatch(session.get("trade_date", "")) is None
                or session["trade_date"] > day
                or session["trade_date"] in seen
                or session.get("price_basis") not in {"SETTLEMENT", "OFFICIAL_CLOSE", "VERIFIED_DAILY_FIX"}
                or not sourced(session.get("source"))
                or not available(session.get("available_at"))):
            errors.append(f"{episode}:commodity_completed_session_invalid")
        else:
            seen.add(session["trade_date"])
    if reference_status == "AVAILABLE" and sessions and isinstance(reference, dict):
        verified_dates = [s.get("trade_date") for s in sessions if isinstance(s, dict)
                          and isinstance(s.get("trade_date"), str)]
        if (verified_dates and reference.get("trade_date") != max(verified_dates)):
            errors.append(f"{episode}:commodity_latest_completed_reference_mismatch")
    driver = review.get("independent_supply_driver")
    if not isinstance(driver, dict) or (
            driver.get("status") not in {"SUPPORTED", "INSUFFICIENT", "COUNTER", "UNVERIFIED"}
            or not has_text(driver.get("finding"))
            or not sourced(driver.get("source"))):
        errors.append(f"{episode}:commodity_supply_driver_invalid")
    if not has_text(review.get("transmission_gap")):
        errors.append(f"{episode}:commodity_transmission_gap_missing")

    if "market_blockers" in review:
        errors.append(f"{episode}:obsolete_commodity_verdict")
    return errors


def _research_audit_errors(item, day):
    episode = item.get("episode_id")
    audit = item.get("confirmation_audit")
    errors = []
    if not isinstance(audit, dict) or audit.get("asof_trade_date") != day:
        return [f"{episode}:confirmation_audit_missing"]
    if audit.get("market_environment") not in {"NORMAL", "EVENT_LIQUIDITY_SHOCK",
                                                "RISK_OFF", "MIXED", "UNCERTAIN"}:
        errors.append(f"{episode}:environment_unclassified")
    environment_reason = audit.get("market_environment_reason")
    environment_source = audit.get("market_environment_source")
    if not has_text(environment_reason):
        errors.append(f"{episode}:environment_reason_missing")
    if not isinstance(environment_source, str) or SOURCE.fullmatch(environment_source) is None:
        errors.append(f"{episode}:environment_source_invalid")
    if audit.get("driver_type") not in {"INDUSTRIAL_GROWTH", "CONTENT_COMMERCIALIZATION",
                                      "COMMODITY", "DEFENSIVE", "OTHER"}:
        errors.append(f"{episode}:driver_unclassified")
    if (item.get("trend_basis") == "COMMODITY") != (audit.get("driver_type") == "COMMODITY"):
        errors.append(f"{episode}:driver_basis_mismatch")
    if THEME_MARKET_FIELDS.intersection(item) or DECISION_FIELDS.intersection(audit):
        errors.append(f"{episode}:theme_market_fields_forbidden")
    if audit.get("catalyst_kind") not in {"EVENT", "SUSTAINED_DRIVER", "COMMODITY_SUPPLY",
                                         "UNVERIFIED"}:
        errors.append(f"{episode}:catalyst_kind_invalid")
    if not has_text(audit.get("catalyst_fact")):
        errors.append(f"{episode}:catalyst_fact_missing")
    if not has_text(audit.get("strongest_counter")):
        errors.append(f"{episode}:counter_review_missing")
    if not has_text(audit.get("decision_reason")):
        errors.append(f"{episode}:confirmation_decision_reason_missing")
    src = audit.get("catalyst_source")
    if not isinstance(src, str) or SOURCE.fullmatch(src) is None:
        errors.append(f"{episode}:catalyst_source_invalid")
    # Use publication time in Beijing, including for overseas markets.
    published = audit.get("catalyst_available_at")
    try:
        moment = datetime.fromisoformat(published)
        if moment.tzinfo is None or moment.utcoffset() is None or (
            moment.astimezone(BEIJING) > datetime.fromisoformat(day + "T18:30:00+08:00")):
            raise ValueError("future or naive")
    except (TypeError, ValueError, OverflowError):
        errors.append(f"{episode}:catalyst_not_available_at_close")
    if audit.get("catalyst_kind") == "UNVERIFIED" and any(
            row.get("benefit_level") in {"CORE", "DIRECT"} and row.get("market_state") in ("候选趋势", "趋势确认")
            for row in item.get("industry_assessments", [])):
        errors.append(f"{episode}:unverified_driver_cannot_progress")
    errors.extend(_commodity_price_review_errors(item, day))
    return errors


def _optional_sector_audit_valid(sector_audit, day):
    """Optional audit quality check; no hard breadth or turnover threshold."""
    if not isinstance(sector_audit, dict) or sector_audit.get("trade_date") != day:
        return False
    sectors, count = sector_audit.get("sectors"), sector_audit.get("industry_count")
    if not isinstance(sectors, list) or not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return False
    ids = [s.get("id") for s in sectors if isinstance(s, dict)]
    return (len(ids) == len(sectors) and all(isinstance(i, str) and i for i in ids)
            and len(set(ids)) == len(ids)
            and sum(i.startswith("industry:") for i in ids) == count)


def _member_line_refs(proposed, reviews):
    """Only today's citations can be checked against the rolling line index."""
    day = proposed["trade_date"]
    refs = set()

    def collect(fact, code=None):
        if not isinstance(fact, dict) or fact.get("trade_date", day) != day:
            return
        source = fact.get("source")
        if isinstance(source, str) and source.startswith(MEMBER_LINE_PREFIX):
            refs.add((code or fact.get("industry_code") or "unknown", source))

    for review in reviews.values():
        for fact in review["evidence"]:
            collect(fact)
    candidates = proposed.get("scan_audit", {}).get("candidate_disposition_audit") or []
    for item in proposed["trends"] + candidates:
        if not isinstance(item, dict):
            continue
        for field in ("supporting_evidence", "contrary_evidence"):
            for fact in item.get(field) or []:
                collect(fact)
        for row in item.get("industry_assessments") or []:
            for ep in row["industry_lifecycle"]["episodes"]:
                collect(ep.get("trigger_evidence"), row["industry_code"])
                for fact in ep.get("confirmation_evidence") or []:
                    collect(fact, row["industry_code"])
    return refs


def _confirmation_errors(proposed, prior_by_id, reviews, sector_audit):
    """Share the close's sector audit between line references and fresh confirmations."""
    day = proposed["trade_date"]
    confirmations = []
    errors = []
    for theme in proposed["trends"]:
        eid = theme.get("episode_id")
        prior = prior_by_id.get(eid, {})
        if prior == theme:
            continue
        audit = theme.get("confirmation_audit")
        if not isinstance(audit, dict):
            continue  # _research_audit_errors reports the missing audit
        facts = (reviews.get(eid) or {}).get("evidence") or []
        rows = [r for r in theme.get("industry_assessments") or [] if isinstance(r, dict)]
        old_rows = {r.get("industry_code"): r for r in prior.get("industry_assessments") or []
                    if isinstance(r, dict)}
        check_counter = True
        for row in rows:
            code = row.get("industry_code")
            episodes = (row.get("industry_lifecycle") or {}).get("episodes") or []
            ep = episodes[-1] if episodes else {}
            fresh = (ep.get("d123_decision") == "CONFIRMED" and ep.get("d123_decision_trade_date") == day
                     and (row != old_rows.get(code) or audit != prior.get("confirmation_audit")))
            if not fresh:
                continue
            if check_counter:
                check_counter = False
                counter = re.sub(r"[\W_]", "", str(audit.get("strongest_counter") or ""))
                reason = re.sub(r"[\W_]", "", str(audit.get("decision_reason") or ""))
                if not counter or counter == reason:
                    errors.append(f"{eid}:independent_counter_required")
            # Match the current industry and day only.
            scoped = [e for e in facts if e["trade_date"] == day and e.get("industry_code") == code]
            evidence = ep["confirmation_evidence"]
            if not all(_valid_window(e) for e in evidence):
                errors.append(f"{code}:confirmation_evidence_invalid")
                continue
            statements = [row.get("market_reason")] + [e["finding"] for e in evidence + scoped]
            if len(rows) == 1:
                statements.extend([audit.get("strongest_counter"), audit.get("decision_reason")])
            confirmations.append((code, evidence, statements, ep.get("confirmation_quote")))

    refs = _member_line_refs(proposed, reviews)
    if not refs and not confirmations:
        return errors
    if sector_audit is None:
        try:
            with open(AUDIT_PATH, encoding="utf-8") as stream:
                sector_audit = json.load(stream)
        except (OSError, ValueError):
            return errors + ["confirmation_sector_audit_unavailable"]
        if not _optional_sector_audit_valid(sector_audit, day):
            return errors + ["confirmation_sector_audit_invalid"]
    sectors = {s["id"]: s for s in sector_audit["sectors"]}
    for code, source in sorted(refs):
        sector = sectors.get(f"industry:{code}", {})
        line = (sector.get("daily_structure") or {}).get("member_line")
        if line is None or source != f"{MEMBER_LINE_PREFIX}{line}":
            errors.append(f"{code}:member_line_mismatch")
    for code, evidence, statements, quote in confirmations:
        errors.extend(confirmation_market_errors(
            code, day, sectors.get(f"industry:{code}"), evidence, statements, quote))
    return errors


def episode_key(name, first_seen):
    return f"{name}#{first_seen}"


def _revision(previous, proposed, source_sha, errors):
    day = proposed["trade_date"]
    old_scan, new_scan = previous["scan_audit"], proposed["scan_audit"]
    if datetime.now(BEIJING).date().isoformat() != day:
        errors.append("same_day_revision_only_allowed_on_trade_date")
    old_copy = dict(old_scan)
    new_copy = dict(new_scan)
    old_revisions = old_copy.pop("same_day_revisions", [])
    new_revisions = new_copy.pop("same_day_revisions", [])
    if new_copy != old_copy:
        errors.append("same_day_original_close_audit_rewritten")
    if (not isinstance(old_revisions, list) or not isinstance(new_revisions, list)
            or new_revisions[:-1] != old_revisions or len(new_revisions) != len(old_revisions) + 1
            or not isinstance(new_revisions[-1], dict)):
        raise ValueError("same_day_revision_audit_missing_or_rewritten")
    revision = new_revisions[-1]
    if revision.get("previous_registry_blob_sha") != source_sha:
        errors.append("same_day_revision_baseline_sha_mismatch")
    if revision.get("previous_generated_at") != previous.get("generated_at"):
        errors.append("same_day_revision_parent_time_mismatch")
    if not has_text(revision.get("reason")):
        errors.append("same_day_revision_reason_missing")
    try:
        previous_time = datetime.fromisoformat(previous["generated_at"])
        revised_time = datetime.fromisoformat(proposed["generated_at"])
        reviewed_time = datetime.fromisoformat(revision["revised_at"])
        if (any(dt.tzinfo is None or dt.utcoffset() is None
                for dt in (previous_time, revised_time, reviewed_time))
                or reviewed_time.date() != datetime.fromisoformat(day + "T00:00:00+08:00").date()
                or reviewed_time.astimezone(BEIJING).date().isoformat() != day
                or revised_time.astimezone(BEIJING).date().isoformat() != day
                or reviewed_time <= previous_time or revised_time != reviewed_time
                or revised_time > datetime.now(BEIJING)):
            raise ValueError("time sequence")
    except (KeyError, TypeError, ValueError, OverflowError):
        errors.append("same_day_revision_time_invalid")
    return revision


def _check_industry_change(prior, current, facts, day):
    """A natural deadline keeps its final row. An early removal needs its own evidence."""
    code = prior["industry_code"]
    scoped = [e for e in facts if e.get("industry_code") == code and e["trade_date"] == day]
    # A correction on the third repair day can still restore confirmation.
    if (current and current["market_state"] == "趋势确认" and prior["market_state"] != "趋势确认"
            and industry_review_phase(prior)[1] == "CONFIRMED"):
        supported = {e["dimension"] for e in scoped if e["direction"] == "SUPPORT"}
        if not CONFIRMATION_DIMENSIONS <= supported:
            return [f"{code}:industry_reconfirmation_support_missing"]
    if not industry_tracking_active(prior):
        return []
    if current and industry_expiry_date(current) == day and not scoped:
        return [f"{code}:industry_expiry_evidence_missing"]
    counters = {e["dimension"] for e in scoped if e["direction"] == "COUNTER"
                and (e["dimension"] != "MARKET_STRUCTURE" or e["impact"] in {"STRUCTURAL", "CRITICAL"})}
    if current is None:
        if "MARKET_STRUCTURE" not in counters or not counters.intersection({"MARKET_BREADTH", "RELATIVE_STRENGTH"}):
            return [f"{code}:industry_exit_without_own_counter"]
    elif prior["market_state"] == "趋势确认" and current["market_state"] != "趋势确认":
        if "MARKET_STRUCTURE" not in counters:
            return [f"{code}:core_downgrade_without_own_counter"]
    return []


def _review_map(batch, old, new, same_day, day, errors):
    ongoing = old.keys() & new.keys()
    if same_day:
        def comparable(t):
            return {k: v for k, v in t.items() if k != "priority_rank"}
        ongoing = {k for k in ongoing if comparable(old[k]) != comparable(new[k])}
    reviews = {}
    for field, expected in (("changes" if same_day else "reviews", ongoing),
                            ("exits", old.keys() - new.keys())):
        entries = batch.get(field, [])
        if not isinstance(entries, list) or len(entries) != len(expected) or {
                r["episode_id"] for r in entries} != expected:
            errors.append(f"{field}_coverage_mismatch")
            continue
        for r in entries:
            eid = r["episode_id"]
            facts = r["evidence"]
            if (not has_text(r.get("reason"))
                    or set(r) != {"episode_id", "reason", "evidence"}
                    or not isinstance(facts, list) or any(not _valid_evidence(f, day) or
                       (same_day and f["trade_date"] != day) for f in facts)
                    or (same_day and field == "changes" and len(facts) < 2)):
                errors.append(f"{eid}:invalid_review")
            reviews[eid] = r
    if same_day and not reviews:
        errors.append("same_day_changes_missing")
    return reviews


def _valid_discovery(scan, day, sector_audit):
    """The frozen roster is for attribution only. Never require a match to the final pool."""
    directions = scan.get("independent_discovery_by_direction")
    count = scan.get("independent_discovery_count")
    if not isinstance(directions, dict) or type(count) is not int or count != len(directions):
        return False
    try:
        frozen = datetime.fromisoformat(scan.get("independent_discovery_frozen_at"))
        if frozen.tzinfo is None or frozen.astimezone(BEIJING).date().isoformat() != day:
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    known = {s["id"] for s in sector_audit["sectors"]} if sector_audit is not None else None
    for name, codes in directions.items():
        if not has_text(name) or not isinstance(codes, list):
            return False
        if any(not isinstance(code, str) or not re.fullmatch(r"S[0-9]{6}", code)
               or (known is not None and "industry:" + code not in known) for code in codes):
            return False
        if len(set(codes)) != len(codes):
            return False
    return True


def _migration_errors(previous, proposed, source_sha, snapshot, sector_audit):
    errors = []
    before, day = previous["trade_date"], proposed["trade_date"]
    if not DAY.fullmatch(before) or not DAY.fullmatch(day) or day < before or not SHA.fullmatch(source_sha):
        return ["invalid_dates_or_baseline"]
    same = before == day
    for book in (previous, proposed):
        scan = book["scan_audit"]
        if (book.get("result_kind") != "a_share_trend_registry" or book.get("status") != "COMPLETE"
                or scan.get(CONTRACT_FIELD) != ACTIVE_RESEARCH_CONTRACT
                or scan.get("sw3_lifecycle_contract") != SW3_CONTRACT
                or scan.get("full_market_scan_completed") is not True):
            return ["independent_active_contract_required"]
    if proposed["schema_version"] != 3 or previous["schema_version"] not in ((3,) if same else (2, 3)):
        return ["schema_version_mismatch"]
    if sector_audit is not None and not _optional_sector_audit_valid(sector_audit, day):
        return ["sector_audit_invalid"]
    if snapshot is not None:
        # Explicit snapshot validation only. Ordinary research does not depend on this file.
        source = sector_audit
        if source is None:
            try:
                with open(AUDIT_PATH, encoding="utf-8") as stream:
                    source = json.load(stream)
            except (OSError, ValueError):
                return ["snapshot_invalid"]
        if not valid_shortlist(snapshot, day, audit_industries(source, day)):
            return ["snapshot_invalid"]
    if same:
        batch = _revision(previous, proposed, source_sha, errors)
        allowed = {"generated_at", "trends", "scan_audit", "priority_scores"}
        if any(previous.get(k) != proposed.get(k) for k in (previous.keys() | proposed.keys()) - allowed):
            errors.append("same_day_protected_fields_changed")
    else:
        if not _valid_discovery(scan, day, sector_audit):
            errors.append("independent_discovery_invalid")
        previous, receipt = active_baseline(previous)
        batch = scan["state_migration_gate"]
        if (batch.get("mode") != "full_close" or batch.get("previous_registry_blob_sha") != source_sha
                or batch.get("previous_registry_trade_date") != before or batch.get("current_trade_date") != day
                or scan.get("same_day_revisions") or "new_confirmation_reviews" in batch):
            errors.append("baseline_sha_or_date_not_frozen")
        if batch.get(ARCHIVE_FIELD) != receipt:
            errors.append("active_baseline_archive_mismatch")

    old = {t["episode_id"]: t for t in previous["trends"]}
    new = {t["episode_id"]: t for t in proposed["trends"]}
    if (len(new) != len(proposed["trends"]) or len(old) != len(previous["trends"])
            or len({t["trend_name"] for t in new.values()}) != len(new)):
        return ["duplicate_theme_identity"]
    if same and list(new) != [k for k in old if k in new]:
        errors.append("same_day_episode_set_or_order_changed")
    prior = index_industries(previous, errors)
    current = index_industries(proposed, errors)
    reviews = _review_map(batch, old, new, same, day, errors)
    if errors:
        return errors

    # A group may lose one benefit link without ending the market episode.
    evidence = {}
    for eid, previous_theme in old.items():
        remaining = new.get(eid, {}).get("industry_codes", [])
        facts = reviews.get(eid, {}).get("evidence", [])
        for row in previous_theme["industry_assessments"]:
            code = row["industry_code"]
            scoped = [e for e in facts if e.get("industry_code") == code]
            evidence.setdefault(code, []).extend(scoped)
            if code in remaining:
                continue
            if same and not industry_tracking_active(row):
                errors.append(f"{code}:same_day_terminal_record_removed")
            elif code in current and not any(
                    e["trade_date"] == day and e["direction"] == "COUNTER" and e["dimension"] in
                    {"INDUSTRY_FUNDAMENTALS", "MAJOR_CATALYST", "SUPPLY_DEMAND"} for e in scoped):
                errors.append(f"{eid}:{code}:unexplained_benefit_removal")

    for code, row in prior.items():
        updated = current.get(code)
        if updated == row:
            continue
        if same and not industry_tracking_active(row) and industry_expiry_date(row) != day:
            errors.append(f"{code}:industry_already_expired")
        if same and updated and row["market_state"] != updated["market_state"] and not evidence[code]:
            errors.append(f"{code}:same_day_industry_evidence_missing")
        errors.extend(_check_industry_change(row, updated, evidence[code], day))

    for code, row in current.items():
        earlier = prior.get(code)
        if earlier and earlier["industry_name"] != row["industry_name"]:
            errors.append(f"{code}:industry_identity_changed")
        errors.extend(validate_industry_lifecycle(row, earlier, day, same_day=same))

    for eid, theme in new.items():
        earlier = old.get(eid)
        name, first = theme["trend_name"], theme["first_seen_trade_date"]
        if not isinstance(name, str) or not name.strip() or eid != episode_key(name, first) or (not earlier and (
                first != day or any(t["trend_name"] == name for t in old.values()))):
            errors.append(f"{eid}:invalid_or_restarted_group")
        if theme.get("trend_basis") not in {"A_SHARE", "COMMODITY"} or theme.get("trend_state") not in T_STATES:
            errors.append(f"{eid}:invalid_research_basis")
        if theme.get("lifecycle_status") == "已失效":
            errors.append(f"{eid}:invalidated_group")
        if not earlier and not theme.get("supporting_evidence"):
            errors.append(f"{eid}:new_group_without_evidence")
        if earlier and same:
            keep = [c for c in earlier["industry_codes"] if c in theme["industry_codes"]]
            if keep != theme["industry_codes"] or any(theme.get(k) != earlier.get(k)
                    for k in ("trend_basis", "trend_state", "lifecycle_status", "first_seen_trade_date", "trend_name")):
                errors.append(f"{eid}:same_day_protected_fields_changed")
            support = earlier.get("supporting_evidence", [])
            if theme.get("supporting_evidence", [])[:len(support)] != support:
                errors.append(f"{eid}:same_day_original_evidence_rewritten")
        if earlier and theme["trend_state"] != earlier["trend_state"] and not any(
                e["trade_date"] == day for e in reviews[eid]["evidence"]):
            errors.append(f"{eid}:no_fresh_evidence")
        if earlier and T_STATE_RANK[theme["trend_state"]] < T_STATE_RANK[earlier["trend_state"]]:
            if not any(e["trade_date"] == day and e["direction"] == "COUNTER"
                       and e["impact"] in {"STRUCTURAL", "CRITICAL"} and e["dimension"] in
                       {"INDUSTRY_FUNDAMENTALS", "SUPPLY_DEMAND", "MAJOR_CATALYST", "COMMODITY_ANCHOR"}
                       for e in reviews[eid]["evidence"]):
                errors.append(f"{eid}:industry_downgrade_without_primary_counter")
        errors.extend(_research_audit_errors(theme, day))
        issue = selection_error(theme)
        if issue:
            errors.append(f"{eid}:{issue}")
        if theme.get("in_new_position_priority") and not str(theme.get("change_reason") or "").strip():
            errors.append(f"{eid}:priority_selection_unexplained")
        for row in theme["industry_assessments"]:
            code = row["industry_code"]
            if (row["evidence_trade_date"] != day
                    or any(not has_text(row.get(k)) for k in ("market_reason", "benefit_reason"))):
                errors.append(f"{code}:sw3_independent_evidence_missing")
    if not errors:
        errors.extend(_confirmation_errors(proposed, old, reviews, sector_audit))
    return errors


def validate(previous, proposed, source_sha, snapshot=None, sector_audit=None):
    try:
        return _migration_errors(canonical_registry(previous), canonical_registry(proposed),
                                 source_sha, snapshot, sector_audit)
    except (KeyError, TypeError, AttributeError, ValueError, IndexError) as exc:
        return ["invalid_migration:" + str(exc)]
