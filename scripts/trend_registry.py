#!/usr/bin/env python3
"""Active trend continuity and evidence-backed exit validation."""
import json
import re
from datetime import datetime, timezone, timedelta

try:
    from scripts.trend_health import AUDIT_PATH
    from scripts.trend_priority import selection_error
    from scripts.industry_lifecycle import (
        DAY, SHA, SOURCE, TRACK, RECOVERY_LIMIT, RECOVERY_TIMEOUT, confirmation_market_errors,
        industry_recovery_days, industry_review_phase, industry_route_confirmed,
        industry_tracking_active, valid_evidence_fields, validate_industry_lifecycle,
    )
    from scripts.trend_research_boundary import (
        CONTRACT as ACTIVE_RESEARCH_CONTRACT, CONTRACT_FIELD, ARCHIVE_FIELD,
        active_baseline, canonical_registry, check_research_reasons, frozen_d3_verdict,
    )
except ModuleNotFoundError:
    from trend_health import AUDIT_PATH
    from trend_priority import selection_error
    from industry_lifecycle import (
        DAY, SHA, SOURCE, TRACK, RECOVERY_LIMIT, RECOVERY_TIMEOUT, confirmation_market_errors,
        industry_recovery_days, industry_review_phase, industry_route_confirmed,
        industry_tracking_active, valid_evidence_fields, validate_industry_lifecycle,
    )
    from trend_research_boundary import (
        CONTRACT as ACTIVE_RESEARCH_CONTRACT, CONTRACT_FIELD, ARCHIVE_FIELD,
        active_baseline, canonical_registry, check_research_reasons, frozen_d3_verdict,
    )

STATES = {"失效": 0, "高潮/衰退": 1, "观察": 2, "新异动": 2,
          "候选趋势": 3, "趋势确认": 4}
T_STATES = {"T0", "T1", "T2", "待核验"}
T_STATE_RANK = {"待核验": 0, "T0": 1, "T1": 2, "T2": 3}
MARKET = set(STATES)


def _pseudo_counter_gap(e):
    """Reject the known missing-proof false-counter pattern only."""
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
            and _review_context_valid(e, after_day))


def _review_context_valid(e, after_day):
    """Only evaluate the window and counter after the shared field checks."""
    window = e.get("window_trading_days")
    return (
        not _pseudo_counter_gap(e)
        and not (e["trade_date"] == after_day
                 and e.get("direction") == "COUNTER"
                 and e.get("dimension") in {"MARKET_STRUCTURE", "MARKET_BREADTH",
                                           "RELATIVE_STRENGTH"}
                 and _positive_only_market_snapshot(e.get("finding")))
        and (window is None or (isinstance(window, int) and not isinstance(window, bool) and window > 0))
    )


def _market_state_evidence(evidence, direction, since, require_confirmation=False, commodity=False):
    """One evidence-quality rule, independent of elapsed trading-day count.

    Market structure must be material; breadth and relative strength provide
    independent corroboration. Industry news cannot substitute for A-share
    participation. Fresh confirmations also pass the daily observation checks.
    """
    fresh = [e for e in evidence if e["direction"] == direction and e["trade_date"] > since]
    structural = any(e["dimension"] == "MARKET_STRUCTURE"
                     and e["impact"] in {"STRUCTURAL", "CRITICAL"} for e in fresh)
    breadth = any(e["dimension"] == "MARKET_BREADTH" for e in fresh)
    relative = any(e["dimension"] == "RELATIVE_STRENGTH" for e in fresh)
    if commodity:
        # The same primary instrument must govern promotion AND invalidation.
        # Equity breadth cannot stand in for a commodity-price counter signal.
        anchor = any(e["dimension"] == "COMMODITY_ANCHOR" and
                     e["impact"] in {"STRUCTURAL", "CRITICAL"} for e in fresh)
        corroboration = any(e["dimension"] in {"SUPPLY_DEMAND", "INDUSTRY_FUNDAMENTALS"}
                            for e in fresh)
        if direction == "COUNTER":
            return structural and anchor and (corroboration if require_confirmation else True)
        return structural and anchor and corroboration if require_confirmation else (
            structural and (anchor or corroboration))
    return structural and breadth and relative if require_confirmation else structural and (breadth or relative)


# Prospective research-decision audit. Checks provenance and internal consistency;
# it cannot verify real-world catalyst truth or profitability.
SW3_CONTRACT = "SW3_V1"

BEIJING = timezone(timedelta(hours=8))



# Foreign-market price closes are asynchronous with the Beijing 18:30 cutoff.
# Requiring a foreign *same-calendar-day* settlement would systematically
# erase eligible trends. This only verifies shape / point-in-time provenance;
# the research model still has to judge the economic and price evidence.
COMMODITY_MARKET_BLOCKERS = {
    "NO_VERIFIABLE_COMPLETED_PRICES",
    "MULTI_SESSION_PRICE_STRUCTURE_INSUFFICIENT",
    "PRICE_STRUCTURE_COUNTER_EVIDENCE",
    "INDEPENDENT_SUPPLY_DRIVER_INSUFFICIENT",
    "INDEPENDENT_SUPPLY_DRIVER_COUNTER_EVIDENCE",
    "PRICE_SOURCE_RELIABILITY_GAP",
}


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

    def explanation(value):
        return isinstance(value, str) and len(value.strip()) >= 12

    reference_status = review.get("reference_status")
    reference = review.get("completed_reference")
    if reference_status not in {"AVAILABLE", "UNAVAILABLE"}:
        errors.append(f"{episode}:commodity_reference_status_invalid")
    if reference_status == "AVAILABLE":
        if (not isinstance(reference, dict)
                or not explanation(reference.get("instrument"))
                or not isinstance(reference.get("trade_date"), str)
                or DAY.fullmatch(reference.get("trade_date", "")) is None
                or reference["trade_date"] > day
                or reference.get("price_basis") not in {"SETTLEMENT", "OFFICIAL_CLOSE", "VERIFIED_DAILY_FIX"}
                or not sourced(reference.get("source"))
                or not available(reference.get("available_at"))):
            errors.append(f"{episode}:commodity_completed_reference_invalid")
    elif reference is not None:
        errors.append(f"{episode}:commodity_unavailable_reference_must_be_null")
    elif not explanation(review.get("reference_gap")):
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
            or not explanation(quote.get("finding"))):
        errors.append(f"{episode}:commodity_intraday_quote_invalid")

    structure = review.get("completed_price_structure")
    if not isinstance(structure, dict):
        errors.append(f"{episode}:commodity_completed_structure_missing")
        structure = {}
    if (structure.get("status") not in {"SUPPORTED", "INSUFFICIENT", "COUNTER", "UNVERIFIED"}
            or not explanation(structure.get("finding"))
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
            or not explanation(driver.get("finding"))
            or not sourced(driver.get("source"))):
        errors.append(f"{episode}:commodity_supply_driver_invalid")
        driver = {}
    if not explanation(review.get("transmission_gap")):
        errors.append(f"{episode}:commodity_transmission_gap_missing")

    if item.get("market_state") == "趋势确认":
        if (reference_status != "AVAILABLE" or structure.get("status") != "SUPPORTED"
                or len(seen) < 2 or driver.get("status") != "SUPPORTED"):
            errors.append(f"{episode}:commodity_confirmation_without_completed_structure_and_supply")

    if item.get("d123_stage") == "D3" and item.get("d123_decision") == "NOT_CONFIRMED":
        blockers = review.get("market_blockers")
        if (not isinstance(blockers, list) or not blockers
                or any(code not in COMMODITY_MARKET_BLOCKERS for code in blockers)
                or len(set(blockers)) != len(blockers)):
            errors.append(f"{episode}:commodity_d3_market_blockers_invalid")
        else:
            if (reference_status == "AVAILABLE" and
                    "NO_VERIFIABLE_COMPLETED_PRICES" in blockers):
                errors.append(f"{episode}:commodity_d3_price_reference_contradiction")
            compatible = {
                "NO_VERIFIABLE_COMPLETED_PRICES": reference_status == "UNAVAILABLE",
                "MULTI_SESSION_PRICE_STRUCTURE_INSUFFICIENT":
                    structure.get("status") in {"INSUFFICIENT", "UNVERIFIED"} or len(seen) < 2,
                "PRICE_STRUCTURE_COUNTER_EVIDENCE": structure.get("status") == "COUNTER",
                "INDEPENDENT_SUPPLY_DRIVER_INSUFFICIENT":
                    driver.get("status") in {"INSUFFICIENT", "UNVERIFIED"},
                "INDEPENDENT_SUPPLY_DRIVER_COUNTER_EVIDENCE":
                    driver.get("status") == "COUNTER",
                "PRICE_SOURCE_RELIABILITY_GAP":
                    reference_status == "UNAVAILABLE" or structure.get("status") == "UNVERIFIED",
            }
            if not any(compatible.get(code, False) for code in blockers):
                errors.append(f"{episode}:commodity_d3_blockers_contradict_supporting_evidence")
    return errors


def _research_audit_errors(item, day, prior=None):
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
    if not isinstance(environment_reason, str) or len(environment_reason.strip()) < 12:
        errors.append(f"{episode}:environment_reason_missing")
    if not isinstance(environment_source, str) or SOURCE.fullmatch(environment_source) is None:
        errors.append(f"{episode}:environment_source_invalid")
    if audit.get("driver_type") not in {"INDUSTRIAL_GROWTH", "CONTENT_COMMERCIALIZATION",
                                      "COMMODITY", "DEFENSIVE", "OTHER"}:
        errors.append(f"{episode}:driver_unclassified")
    if (item.get("trend_basis") == "COMMODITY") != (audit.get("driver_type") == "COMMODITY"):
        errors.append(f"{episode}:driver_basis_mismatch")
    if audit.get("discovery_basis") not in {"ONE_DAY_SURGE", "CONTINUING_STRUCTURE",
                                           "SUSTAINED_FUNDAMENTAL", "COMMODITY_STRUCTURE"}:
        errors.append(f"{episode}:discovery_basis_missing")
    if (prior is None and audit.get("discovery_basis") == "ONE_DAY_SURGE"
            and item.get("market_state") != "观察"):
        errors.append(f"{episode}:one_day_surge_must_observe")
    if audit.get("catalyst_kind") not in {"EVENT", "SUSTAINED_DRIVER", "COMMODITY_SUPPLY",
                                         "UNVERIFIED"}:
        errors.append(f"{episode}:catalyst_kind_invalid")
    if not isinstance(audit.get("catalyst_fact"), str) or len(audit["catalyst_fact"].strip()) < 12:
        errors.append(f"{episode}:catalyst_fact_missing")
    if not isinstance(audit.get("strongest_counter"), str) or len(audit["strongest_counter"].strip()) < 12:
        errors.append(f"{episode}:counter_review_missing")
    if not isinstance(audit.get("decision_reason"), str) or len(audit["decision_reason"].strip()) < 12:
        errors.append(f"{episode}:confirmation_decision_reason_missing")
    if audit.get("decision_state") != item.get("market_state"):
        errors.append(f"{episode}:confirmation_decision_state_mismatch")
    src = audit.get("catalyst_source")
    if not isinstance(src, str) or SOURCE.fullmatch(src) is None:
        errors.append(f"{episode}:catalyst_source_invalid")
    # Exact publication / accessibility cutoff matters for Tesla and global oil.
    published = audit.get("catalyst_available_at")
    try:
        moment = datetime.fromisoformat(published)
        if moment.tzinfo is None or moment.utcoffset() is None or (
            moment.astimezone(BEIJING) > datetime.fromisoformat(day + "T18:30:00+08:00")):
            raise ValueError("future or naive")
    except (TypeError, ValueError, OverflowError):
        errors.append(f"{episode}:catalyst_not_available_at_close")
    core = audit.get("core_industry_codes")
    codes = item.get("industry_codes") or []
    if not isinstance(core, list) or not isinstance(codes, list) or (
            not all(isinstance(x, str) for x in core) or
            len(set(core)) != len(core) or any(x not in codes for x in core)):
        errors.append(f"{episode}:core_industry_identity_invalid")
    elif item.get("market_state") == "趋势确认" and item.get("trend_basis") != "COMMODITY" and not core:
        errors.append(f"{episode}:confirmed_core_missing")
    if item.get("market_state") in {"候选趋势", "趋势确认"}:
        if audit.get("catalyst_kind") == "UNVERIFIED":
            errors.append(f"{episode}:unverified_driver_cannot_progress")
        if audit.get("discovery_basis") == "ONE_DAY_SURGE":
            errors.append(f"{episode}:surge_alone_cannot_progress")
    if item.get("market_state") != "趋势确认":
        blocker = audit.get("specific_blocker")
        if not isinstance(blocker, str) or len(blocker.strip()) < 12:
            errors.append(f"{episode}:confirmation_blocker_missing")
    else:
        sufficient = audit.get("first_sufficient_evidence_trade_date")
        if not isinstance(sufficient, str) or not DAY.fullmatch(sufficient) or sufficient > day:
            errors.append(f"{episode}:first_sufficient_evidence_date_missing")
    # Prospective evidence quality only: never rewrite or invalidate old closes.
    if _positive_only_market_snapshot(audit.get("strongest_counter")):
        errors.append(f"{episode}:positive_snapshot_as_strongest_counter")
    if (item.get("market_state") != "趋势确认" and
            audit.get("specific_blocker", "").strip() ==
            "仍需更多有效收盘承接、产业盈利传导与核心行业广度的共同确认。"):
        errors.append(f"{episode}:generic_confirmation_blocker")
    for evidence in item.get("contrary_evidence") or []:
        if (isinstance(evidence, dict) and evidence.get("trade_date") == day
                and evidence.get("direction") == "COUNTER"
                and evidence.get("dimension") in {
                    "MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH"}
                and _positive_only_market_snapshot(evidence.get("finding"))):
            errors.append(f"{episode}:positive_market_snapshot_as_counter")
    # Keep frozen historical findings untouched; check new counters only.
    for evidence in item.get("contrary_evidence") or []:
        if (isinstance(evidence, dict)
                and evidence.get("trade_date") == day
                and _pseudo_counter_gap(evidence)):
            errors.append(f"{episode}:missing_proof_mislabeled_counter")
    errors.extend(_commodity_price_review_errors(item, day))
    return errors


# One-day-surges get a bounded research *decision*, never an automatic
# confirmation. The counter is made from actual completed registry-review
# sessions, not elapsed calendar days (weekends/holidays are excluded).
SURGE_DIMENSIONS = {"market_environment", "catalyst", "beneficiary_chain",
                    "funding_strength", "breadth", "relative_strength",
                    "price_structure", "counter_evidence"}
SURGE_STATUSES = {"SUPPORTED", "COUNTER", "INSUFFICIENT", "UNVERIFIED",
                  "ASSESSED", "NOT_APPLICABLE"}


def _surge_review_errors(item, previous, day):
    episode = item.get("episode_id")
    audit = item.get("confirmation_audit") or {}
    prior_review = previous.get("surge_followup") if isinstance(previous, dict) else None
    if prior_review is not None and not isinstance(prior_review, dict):
        return [f"{episode}:previous_surge_followup_invalid"]
    review = item.get("surge_followup")
    starts_now = (previous is None and
                  item.get("initial_discovery_basis", audit.get("discovery_basis")) == "ONE_DAY_SURGE")
    if not starts_now and prior_review is None:
        # Pre-existing industry trends and non-surge discoveries are unaffected.
        if review is not None:
            return [f"{episode}:surge_followup_without_surge_origin"]
        return []
    if not isinstance(review, dict):
        return [f"{episode}:surge_followup_missing"]
    errors = []
    source_day = (day if starts_now else prior_review.get("trigger_trade_date"))
    if review.get("trigger_trade_date") != source_day:
        errors.append(f"{episode}:surge_trigger_date_changed")
    old_sessions = (prior_review.get("sessions") if prior_review else [])
    sessions = review.get("sessions")
    if not isinstance(sessions, list):
        return errors + [f"{episode}:surge_sessions_not_list"]
    if not isinstance(old_sessions, list):
        return errors + [f"{episode}:previous_surge_sessions_invalid"]
    if sessions[:len(old_sessions)] != old_sessions:
        errors.append(f"{episode}:surge_session_history_rewritten")
    if prior_review and prior_review.get("decision") in {"CONFIRMED", "NOT_CONFIRMED"}:
        # Initial three-session judgement is frozen. A later, independent
        # confirmation may still occur based on NEW evidence.
        if review != prior_review:
            errors.append(f"{episode}:surge_final_judgement_rewritten")
        return errors
    if len(sessions) != len(old_sessions) + 1:
        errors.append(f"{episode}:surge_review_not_updated_this_close")
    elif not isinstance(sessions[-1], dict) or sessions[-1].get("trade_date") != day:
        errors.append(f"{episode}:surge_review_trade_date_mismatch")
    if len(sessions) > 3:
        errors.append(f"{episode}:surge_review_overdue")
    for n, row in enumerate(sessions):
        if not isinstance(row, dict):
            errors.append(f"{episode}:surge_session_invalid")
            continue
        dt = row.get("trade_date")
        prior_dt = sessions[n-1].get("trade_date") if n and isinstance(sessions[n-1], dict) else None
        if (not isinstance(dt, str) or not DAY.fullmatch(dt) or dt > day or
                (n and (not isinstance(prior_dt, str) or dt <= prior_dt))):
            errors.append(f"{episode}:surge_session_date_invalid")
        dimensions = row.get("dimensions")
        if not isinstance(dimensions, dict) or set(dimensions) != SURGE_DIMENSIONS:
            errors.append(f"{episode}:surge_evidence_matrix_incomplete")
            continue
        for name, evidence in dimensions.items():
            if (not isinstance(evidence, dict) or
                evidence.get("status") not in SURGE_STATUSES or
                not isinstance(evidence.get("finding"), str) or
                len(evidence["finding"].strip()) < 12 or
                not isinstance(evidence.get("source"), str) or
                SOURCE.fullmatch(evidence["source"]) is None):
                errors.append(f"{episode}:{name}:surge_evidence_invalid")
        funding = dimensions.get("funding_strength")
        if isinstance(funding, dict):
            # Relative volume/turnover is a participation proxy, NOT proof of
            # net capital inflow or the identity of buyers.
            if (funding.get("measurement_basis") not in
                    {"PRICE_VOLUME_PROXY", "VERIFIED_NET_FLOW", "UNVERIFIED"} or
                    not isinstance(funding.get("observation_window"), str) or
                    len(funding["observation_window"].strip()) < 4 or
                    (funding.get("measurement_basis") == "UNVERIFIED" and
                     funding.get("status") == "SUPPORTED")):
                errors.append(f"{episode}:funding_strength_basis_invalid")
        breadth = dimensions.get("breadth")
        if isinstance(breadth, dict) and breadth.get("status") == "SUPPORTED":
            count = breadth.get("sample_size")
            rising = breadth.get("advancing_count")
            if (type(count) is not int or count <= 0 or
                    type(rising) is not int or rising < 0 or rising > count):
                errors.append(f"{episode}:breadth_sample_invalid")
    decision = review.get("decision")
    if decision not in {"PENDING", "CONFIRMED", "NOT_CONFIRMED"}:
        errors.append(f"{episode}:surge_decision_invalid")
    if len(sessions) == 1 and decision != "PENDING":
        errors.append(f"{episode}:surge_day_one_cannot_confirm")
    if len(sessions) >= 3 and decision == "PENDING":
        errors.append(f"{episode}:surge_third_close_decision_missing")
    if decision == "PENDING":
        if review.get("decision_trade_date") is not None:
            errors.append(f"{episode}:surge_pending_has_decision_date")
    else:
        if (not sessions or not isinstance(sessions[-1], dict) or
                review.get("decision_trade_date") != sessions[-1].get("trade_date")):
            errors.append(f"{episode}:surge_final_date_invalid")
        if decision == "CONFIRMED":
            if item.get("market_state") != "趋势确认":
                errors.append(f"{episode}:surge_confirmed_state_mismatch")
            # All real-world claims still require human/model evidence review.
            needed = {"catalyst", "price_structure"}
            if item.get("trend_basis") != "COMMODITY":
                needed |= {"beneficiary_chain", "funding_strength", "breadth",
                           "relative_strength"}
            latest = sessions[-1].get("dimensions") if sessions and isinstance(sessions[-1], dict) else {}
            if (audit.get("market_environment") == "EVENT_LIQUIDITY_SHOCK" and
                    (not isinstance(review.get("event_independent_evidence"), dict) or
                     review["event_independent_evidence"].get("status") != "SUPPORTED" or
                     not isinstance(review["event_independent_evidence"].get("finding"), str) or
                     len(review["event_independent_evidence"]["finding"].strip()) < 12 or
                     not isinstance(review["event_independent_evidence"].get("source"), str) or
                     SOURCE.fullmatch(review["event_independent_evidence"]["source"]) is None)):
                errors.append(f"{episode}:surge_event_without_independent_sector_evidence")
            for name in needed:
                if (not isinstance(latest, dict) or
                    not isinstance(latest.get(name), dict) or
                    latest[name].get("status") != "SUPPORTED"):
                    errors.append(f"{episode}:{name}:surge_confirmed_without_support")
        elif decision == "NOT_CONFIRMED" and item.get("market_state") == "趋势确认":
            errors.append(f"{episode}:surge_not_confirmed_state_mismatch")
    return errors


def _d123_stage_errors(item, previous, day):
    """D3 is a terminal yes/no verdict, NOT another ongoing tracking phase.

    Market-state monitoring continues separately after a confirmed verdict.
    """
    episode = item.get("episode_id", "unknown")
    stage = item.get("d123_stage")
    prior_stage = previous.get("d123_stage") if isinstance(previous, dict) else None
    if stage is None or (previous is not None and prior_stage is None):
        return [f"{episode}:d123_stage_missing"]
    errors = []
    if stage not in {"D1", "D2", "D3"}:
        return [f"{episode}:d123_stage_invalid"]
    trigger = item.get("d123_trigger_trade_date")
    if not isinstance(trigger, str) or DAY.fullmatch(trigger) is None or trigger > day:
        errors.append(f"{episode}:d123_trigger_invalid")
    decision = item.get("d123_decision")
    decision_day = item.get("d123_decision_trade_date")
    if decision not in {"PENDING", "CONFIRMED", "NOT_CONFIRMED"}:
        errors.append(f"{episode}:d123_decision_invalid")
    if stage == "D1" and decision not in {"PENDING", "CONFIRMED"}:
        errors.append(f"{episode}:d123_first_day_invalid_decision")
    if stage == "D1" and decision == "CONFIRMED":
        if item.get("initial_discovery_basis") == "ONE_DAY_SURGE":
            errors.append(f"{episode}:d123_day_one_surge_cannot_confirm")
        if decision_day != trigger:
            errors.append(f"{episode}:d123_day_one_date_mismatch")
    if stage == "D2" and decision not in {"PENDING", "CONFIRMED"}:
        errors.append(f"{episode}:d123_early_decision_invalid")
    if stage == "D3" and decision not in {"CONFIRMED", "NOT_CONFIRMED"}:
        errors.append(f"{episode}:d123_final_decision_missing")
    if decision == "PENDING":
        if decision_day is not None:
            errors.append(f"{episode}:d123_pending_has_decision_date")
    elif decision in {"CONFIRMED", "NOT_CONFIRMED"}:
        if (not isinstance(decision_day, str) or DAY.fullmatch(decision_day) is None
                or not isinstance(trigger, str) or decision_day < trigger or decision_day > day):
            errors.append(f"{episode}:d123_final_date_invalid")
    backfill = item.get("d123_backfill_audit")
    if backfill is not None or item.get("backfill_audit") is not None:
        errors.append(f"{episode}:historical_backfill_not_allowed")
    if previous is None:
        if stage == "D1":
            initial = item.get("initial_discovery_basis")
            trigger_evidence = item.get("d123_trigger_evidence")
            if initial not in {"ONE_DAY_SURGE", "CONTINUING_STRUCTURE",
                               "SUSTAINED_FUNDAMENTAL", "COMMODITY_STRUCTURE"} or (
                    initial != (item.get("confirmation_audit") or {}).get("discovery_basis")):
                errors.append(f"{episode}:initial_discovery_basis_missing_or_mismatch")
            if (not _valid_evidence(trigger_evidence, day) or
                    trigger_evidence.get("trade_date") != day or
                    trigger_evidence.get("direction") != "SUPPORT" or
                    trigger_evidence.get("dimension") not in {
                        "MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH",
                        "COMMODITY_ANCHOR", "MAJOR_CATALYST"}):
                errors.append(f"{episode}:fresh_d1_trigger_missing")
            if trigger != day:
                errors.append(f"{episode}:d123_first_day_mismatch")
        else:
            errors.append(f"{episode}:new_cycle_must_start_d1")
    else:
        if previous.get("initial_discovery_basis") != item.get("initial_discovery_basis"):
            errors.append(f"{episode}:initial_discovery_basis_rewritten")
        if previous.get("d123_trigger_evidence") != item.get("d123_trigger_evidence"):
            errors.append(f"{episode}:d123_trigger_evidence_rewritten")
        if trigger != previous.get("d123_trigger_trade_date"):
            errors.append(f"{episode}:d123_trigger_changed")
        prior_decision = previous.get("d123_decision")
        if prior_decision in {"CONFIRMED", "NOT_CONFIRMED"}:
            # A final D2 confirmation or D3 judgement cannot be revised;
            # a later market-state downgrade/upgrade is independent.
            if stage != prior_stage:
                errors.append(f"{episode}:d123_closed_stage_changed")
            if decision != prior_decision or decision_day != previous.get("d123_decision_trade_date"):
                errors.append(f"{episode}:d123_final_decision_rewritten")
        else:
            expected = {"D1": "D2", "D2": "D3"}.get(prior_stage)
            if stage != expected:
                errors.append(f"{episode}:d123_progression_invalid")
            if decision in {"CONFIRMED", "NOT_CONFIRMED"} and decision_day != day:
                errors.append(f"{episode}:d123_new_verdict_date_invalid")
        if backfill != previous.get("d123_backfill_audit"):
            errors.append(f"{episode}:d123_backfill_audit_rewritten")
    if (decision == "CONFIRMED" and
            (prior_stage is None or previous.get("d123_decision") == "PENDING") and
            item.get("market_state") != "趋势确认"):
        errors.append(f"{episode}:d123_confirmation_state_mismatch")
    if (decision == "NOT_CONFIRMED" and prior_stage is not None and
            previous.get("d123_decision") == "PENDING" and
            item.get("market_state") == "趋势确认"):
        errors.append(f"{episode}:d123_negative_verdict_state_mismatch")
    return errors


def _container_errors(theme, prior=None):
    """Pending industries may finish their own window, never extend a settled theme."""
    frozen = frozen_d3_verdict(theme)
    if not frozen and (theme.get("d123_decision") != "CONFIRMED" or theme.get("trend_basis") == "COMMODITY"):
        return []
    episode = theme.get("episode_id")
    if frozen and theme.get("market_state") == "趋势确认":
        return [f"{episode}:unconfirmed_container_cannot_confirm"]
    active = [r for r in theme.get("industry_assessments") or []
              if isinstance(r, dict) and industry_tracking_active(r)]
    if not active:
        return [f"{episode}:d3_not_confirmed_must_exit"] if frozen else []
    if any(industry_review_phase(r)[1] == "CONFIRMED" for r in active):
        return []
    pending = {r["industry_code"] for r in (prior or {}).get("industry_assessments") or []
               if industry_review_phase(r)[1] == "PENDING"}
    if any(r.get("industry_code") not in pending for r in active):
        return [f"{episode}:pending_industry_cannot_extend_theme"]
    return []


def _industry_baseline(themes):
    rows = {}
    for theme in themes:
        for row in theme.get("industry_assessments") or []:
            if isinstance(row, dict) and row.get("industry_code"):
                rows.setdefault(row["industry_code"], row)
    return rows


def _industry_outcome_errors(previous, proposed):
    """One SW3 outcome across all themes, including rows removed at this close."""
    errors = []
    seen = {}
    current = {}
    for theme in proposed["trends"]:
        eid = theme["episode_id"]
        rows = theme.get("industry_assessments") or []
        current[eid] = set()
        if (theme.get("market_state") == "趋势确认" and theme.get("trend_basis") != "COMMODITY"
                and not any(industry_route_confirmed(row) for row in rows)):
            errors.append(f"{eid}:confirmed_without_confirmed_sw3")
        for row in rows:
            code = row["industry_code"]
            current[eid].add(code)
            other = seen.setdefault(code, row)
            if (row.get("market_state") != other.get("market_state")
                    or row.get("industry_lifecycle") != other.get("industry_lifecycle")):
                errors.append(f"{code}:cross_theme_industry_lifecycle_mismatch")

    for theme in previous["trends"]:
        kept = current.get(theme["episode_id"], set())
        for row in theme.get("industry_assessments") or []:
            code = row["industry_code"]
            if (code not in kept and code in seen and industry_tracking_active(row)
                    and industry_tracking_active(seen[code])):
                errors.append(f"{code}:cross_theme_industry_exit_conflict")
    return errors


def _industry_review_errors(prior, evidence, day, *, now=None, same_day=False):
    """Apply the same per-industry evidence rule on partial and whole-theme exits."""
    episode = prior["episode_id"]
    rows = [r for r in prior.get("industry_assessments") or [] if industry_tracking_active(r)]
    current = {r.get("industry_code"): r for r in (now or {}).get("industry_assessments") or []
               if isinstance(r, dict)}
    recovery_exit = any(f.get("exit_reason_code") == RECOVERY_TIMEOUT for f in evidence)
    if now is None and frozen_d3_verdict(prior) and not rows:
        return [f"{episode}:missing_container_industries"]
    if (now is not None and prior.get("d123_decision") == "CONFIRMED"
            and prior.get("trend_basis", "A_SHARE") == "A_SHARE"):
        # A final D3 row is an archive record, not a reason to retain an empty theme.
        if not current or (recovery_exit and not any(industry_tracking_active(r) for r in current.values())):
            return [f"{episode}:empty_confirmed_theme_must_exit"]

    errors = []
    removed = {r["industry_code"]: r for r in rows if r["industry_code"] not in current}
    expired = set()
    for fact in evidence:
        reason = fact.get("exit_reason_code")
        if reason not in (RECOVERY_TIMEOUT, "D3_NOT_CONFIRMED"):
            continue
        code = fact.get("industry_code")
        row = removed.get(code) if isinstance(code, str) else None
        valid = (row and code not in expired and fact["trade_date"] == day
                 and fact["dimension"] == "MARKET_STRUCTURE"
                 and fact.get("industry_name") and fact["industry_name"] == row.get("industry_name"))
        if reason == RECOVERY_TIMEOUT:
            valid = valid and industry_recovery_days(row, before=day) >= RECOVERY_LIMIT - 1
            issue = "invalid_recovery_exit"
        else:
            # Only a departing theme lacks a current row for its child's first D3.
            valid = (valid and now is None and not same_day
                     and industry_review_phase(row)[:2] == ("D2", "PENDING"))
            issue = "invalid_industry_d3_exit"
        if valid:
            expired.add(code)
        else:
            errors.append(f"{episode}:{code}:{issue}")

    for row in rows:
        code = row["industry_code"]
        if code in expired:
            continue
        scoped = [e for e in evidence if e.get("industry_code") == code and e["trade_date"] == day]
        if code not in current:
            if not _market_state_evidence(scoped, "COUNTER", "0000-00-00"):
                issue = ("industry_exit_without_own_counter" if now is None or industry_review_phase(row)[1] == "CONFIRMED"
                         else "active_industry_silently_removed")
                errors.append(f"{episode}:{code}:{issue}")
        elif row["market_state"] == "趋势确认" and current[code].get("market_state") != "趋势确认":
            if not any(e["direction"] == "COUNTER" and e["impact"] in {"STRUCTURAL", "CRITICAL"}
                       for e in scoped):
                errors.append(f"{episode}:{code}:core_downgrade_without_own_counter")
        elif (row["market_state"] != "趋势确认" and industry_review_phase(row)[1] == "CONFIRMED"
              and current[code].get("market_state") == "趋势确认"
              and not _market_state_evidence(scoped, "SUPPORT", "0000-00-00", require_confirmation=True)):
            errors.append(f"{episode}:{code}:industry_recovery_without_own_support")
    return errors


def _d123_terminal_exit_errors(review, prior, day, *, same_day=False):
    """D3 research timeout is not a fabricated market-structure invalidation."""
    episode = prior.get("episode_id", "unknown")
    errors = []
    old_stage, old_decision = prior.get("d123_stage"), prior.get("d123_decision")
    verdict = frozen_d3_verdict(prior)
    if verdict:
        # The original decision is linked by the immutable baseline. Never date it anew.
        decided = verdict["d123_decision_trade_date"]
        if (review.get("d123_final_audit") != verdict or review.get("proposed_market_state") != "失效"
                or not isinstance(decided, str) or not DAY.fullmatch(decided)
                or decided > day or (decided == day and not same_day)):
            errors.append(f"{episode}:frozen_d3_verdict_mismatch")
        return errors
    if same_day or not (old_stage == "D2" and old_decision == "PENDING"):
        return [f"{episode}:d3_timeout_prior_stage_invalid"]
    if review.get("proposed_market_state") != "失效":
        errors.append(f"{episode}:d3_timeout_exit_state_invalid")
    final = review.get("d123_final_audit")
    if not isinstance(final, dict):
        return errors + [f"{episode}:d3_timeout_final_audit_missing"]
    virtual = dict(prior)
    virtual.update(final)
    if (virtual.get("d123_stage") != "D3" or
            virtual.get("d123_decision") != "NOT_CONFIRMED" or
            virtual.get("market_state") not in {"观察", "候选趋势"} or
            virtual.get("d123_trigger_trade_date") != prior.get("d123_trigger_trade_date")):
        errors.append(f"{episode}:d3_timeout_verdict_invalid")
    if old_stage == "D2" and virtual.get("d123_decision_trade_date") != day:
        errors.append(f"{episode}:d3_timeout_verdict_not_current")
    if not isinstance(final.get("confirmation_audit"), dict):
        errors.append(f"{episode}:d3_timeout_research_snapshot_missing")
    else:
        errors.extend(_research_audit_errors(virtual, day, prior))
    dimensions = final.get("dimensions")
    if not isinstance(dimensions, dict) or set(dimensions) != SURGE_DIMENSIONS:
        errors.append(f"{episode}:d3_timeout_eight_dimensions_missing")
    else:
        for name, item in dimensions.items():
            if (not isinstance(item, dict) or item.get("status") not in SURGE_STATUSES or
                    not isinstance(item.get("finding"), str) or
                    len(item["finding"].strip()) < 12 or
                    not isinstance(item.get("source"), str) or
                    SOURCE.fullmatch(item["source"]) is None):
                errors.append(f"{episode}:d3_timeout_{name}_unsubstantiated")
    errors.extend(_d123_stage_errors(virtual, prior, day))
    if prior.get("surge_followup") is not None:
        if not isinstance(final.get("surge_followup"), dict):
            errors.append(f"{episode}:d3_timeout_surge_final_missing")
        else:
            errors.extend(_surge_review_errors(virtual, prior, day))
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



def _confirmation_errors(proposed, prior_by_id, reviews, sector_audit):
    """Audit fresh decisions, including SW3 confirmations under pending themes."""
    day = proposed["trade_date"]
    sectors = None
    errors = []
    for theme in proposed["trends"]:
        eid = theme.get("episode_id")
        prior = prior_by_id.get(eid, {})
        if prior == theme:
            continue
        audit = theme.get("confirmation_audit")
        if not isinstance(audit, dict):
            continue  # _research_audit_errors reports the missing audit
        confirming = theme.get("market_state") == "趋势确认" and (
            (theme.get("d123_decision_trade_date") == day and audit != prior.get("confirmation_audit"))
            or prior.get("d123_decision") == "PENDING" or not prior)
        core = audit.get("core_industry_codes") or []
        if confirming:
            counter = re.sub(r"[\W_]", "", str(audit.get("strongest_counter") or ""))
            if not counter or counter == re.sub(r"[\W_]", "", str(audit.get("decision_reason") or "")):
                errors.append(f"{eid}:independent_counter_required")
            if str(audit.get("specific_blocker") or "").strip():
                errors.append(f"{eid}:unresolved_confirmation_blocker")

        facts = (reviews.get(eid) or {}).get("evidence") or []
        rows = [r for r in theme.get("industry_assessments") or [] if isinstance(r, dict)]
        old_rows = {r.get("industry_code"): r for r in prior.get("industry_assessments") or []
                    if isinstance(r, dict)}
        for row in rows:
            code = row.get("industry_code")
            episodes = (row.get("industry_lifecycle") or {}).get("episodes") or []
            ep = episodes[-1] if episodes else {}
            fresh = (ep.get("d123_decision") == "CONFIRMED" and ep.get("d123_decision_trade_date") == day
                     and row != old_rows.get(code))
            primary = (confirming and theme.get("d123_stage") == "D2"
                       and theme.get("trend_basis") != "COMMODITY" and code in core)
            if not fresh and not primary:
                continue
            if sectors is None:
                # Both the assembly and standalone migration CLI allow an explicit
                # audit. Otherwise use the same input as the close's health step.
                if sector_audit is None:
                    try:
                        with open(AUDIT_PATH, encoding="utf-8") as stream:
                            sector_audit = json.load(stream)
                    except (OSError, ValueError):
                        return errors + ["confirmation_sector_audit_unavailable"]
                    if not _optional_sector_audit_valid(sector_audit, day):
                        return errors + ["confirmation_sector_audit_invalid"]
                sectors = {s["id"]: s for s in sector_audit["sectors"]}
            # Migration reviews already passed _valid_evidence. Only select the
            # current industry's facts here, including previously confirmed cores.
            scoped = [e for e in facts if e["trade_date"] == day and e.get("industry_code") == code]
            if primary and not _market_state_evidence(
                    scoped, "SUPPORT", "0000-00-00", require_confirmation=True):
                errors.append(f"{eid}:{code}:core_confirmation_evidence_incomplete")
            evidence = ep["confirmation_evidence"] if fresh else scoped
            # The lifecycle gate checked date, industry, source and dimensions.
            if fresh and not all(_review_context_valid(e, day) for e in evidence):
                errors.append(f"{code}:confirmation_evidence_invalid")
                continue
            statements = [row.get("market_reason")] + [e["finding"] for e in evidence]
            if fresh:
                statements.extend(e["finding"] for e in scoped)
            if confirming and len(rows) == 1:
                statements.extend([audit.get("strongest_counter"), audit.get("decision_reason")])
            errors.extend(confirmation_market_errors(
                code, day, sectors.get(f"industry:{code}"), evidence, statements))
    return errors


def tracking(item):
    return item.get("market_state") in TRACK and item.get("lifecycle_status") != "已失效"


def episode_key(name, first_seen):
    return f"{name}#{first_seen}"


def _exit_review_errors(prior_by_id, curr_by_id, exits, before, day):
    """Use the same exit evidence and coverage for a new close and a correction."""
    errors = []
    departing = prior_by_id.keys() - curr_by_id.keys()
    same_day = before == day
    if not isinstance(exits, list) or not all(isinstance(r, dict) for r in exits):
        return ["exits_not_list"]
    by_exit = {r.get("episode_id"): r for r in exits}
    if len(by_exit) != len(exits):
        errors.append("duplicate_exit_episode_id")
    if set(by_exit) != departing:
        errors.append("exit_review_coverage_mismatch")
    for episode in departing:
        prior = prior_by_id[episode]
        review = by_exit.get(episode)
        if review is None:
            errors.append(f"{episode}:active_silently_removed")
            continue
        if (review.get("decision") != "EXIT" or
                review.get("previous_market_state") != prior.get("market_state") or
                review.get("previous_trend_state") != prior.get("trend_state")):
            errors.append(f"{episode}:exit_review_state_mismatch")
        if review.get("proposed_market_state") not in MARKET - TRACK:
            errors.append(f"{episode}:exit_target_not_inactive")
        if not isinstance(review.get("reason"), str) or len(review["reason"].strip()) < 12:
            errors.append(f"{episode}:exit_reason_missing")
        evidence = review.get("evidence")
        if not isinstance(evidence, list):
            evidence = []
            errors.append(f"{episode}:exit_evidence_invalid")
        valid = [f for f in evidence if _valid_evidence(f, day)
                 and (not same_day or f["trade_date"] == day)]
        if len(valid) != len(evidence):
            errors.append(f"{episode}:exit_evidence_invalid")
        reason_code = review.get("exit_reason_code")
        errors.extend(_industry_review_errors(prior, valid, day, same_day=same_day))
        if frozen_d3_verdict(prior) and reason_code != "D3_NOT_CONFIRMED":
            errors.append(f"{episode}:frozen_d3_exit_reason_mismatch")
        elif reason_code == "D3_NOT_CONFIRMED":
            errors.extend(_d123_terminal_exit_errors(review, prior, day, same_day=same_day))
        elif reason_code == RECOVERY_TIMEOUT:
            if (prior.get("trend_basis", "A_SHARE") != "A_SHARE"
                    or prior.get("d123_decision") != "CONFIRMED"
                    or review.get("proposed_market_state") != "失效"
                    or not any(f.get("exit_reason_code") == RECOVERY_TIMEOUT for f in valid)):
                errors.append(f"{episode}:invalid_theme_recovery_exit")
        elif reason_code == "MARKET_INVALIDATED":
            if same_day and prior.get("d123_decision") != "CONFIRMED":
                errors.append(f"{episode}:same_day_market_exit_requires_confirmation")
            commodity = prior.get("trend_basis") == "COMMODITY"
            since = "0000-00-00" if same_day else before
            if not _market_state_evidence(valid, "COUNTER", since,
                                          require_confirmation=commodity, commodity=commodity):
                errors.append(f"{episode}:exit_without_independent_market_counter")
        else:
            errors.append(f"{episode}:exit_reason_code_missing_or_invalid")
    return errors


def _same_day_revision_errors(previous, proposed, source_sha, snapshot=None, sector_audit=None):
    """Allow today's corrected publication, without replaying D1/D2 or erasing history.

    Surviving episodes keep their order. Only the appended revision can
    account for departures, leaving the original close and earlier audits intact.
    """
    import copy
    errors = []
    day = previous.get("trade_date")
    if not isinstance(day, str) or DAY.fullmatch(day) is None:
        return ["same_day_invalid_trade_date"]
    if datetime.now(BEIJING).date().isoformat() != day:
        errors.append("same_day_revision_only_allowed_on_trade_date")
    if not isinstance(source_sha, str) or SHA.fullmatch(source_sha) is None:
        errors.append("invalid_previous_blob_sha")
    if (previous.get("schema_version") != 2 or proposed.get("schema_version") != 2 or
            previous.get("result_kind") != "a_share_trend_registry" or
            proposed.get("result_kind") != "a_share_trend_registry" or
            previous.get("status") != "COMPLETE" or proposed.get("status") != "COMPLETE"):
        errors.append("same_day_registry_contract_invalid")
    if snapshot is not None and (snapshot.get("trade_date") != day or
                                 snapshot.get("point_in_time_eligible") is not True or
                                 snapshot.get("auxiliary_only") is not True):
        errors.append("snapshot_invalid")
    old_scan, new_scan = previous.get("scan_audit"), proposed.get("scan_audit")
    if not isinstance(old_scan, dict) or not isinstance(new_scan, dict):
        return errors + ["same_day_scan_audit_missing"]
    if old_scan.get("full_market_scan_completed") is not True:
        errors.append("full_market_scan_incomplete")
    if new_scan.get("full_market_scan_completed") is not True:
        errors.append("full_market_scan_incomplete")
    old_copy = copy.deepcopy(old_scan)
    new_copy = copy.deepcopy(new_scan)
    old_revisions = old_copy.pop("same_day_revisions", [])
    new_revisions = new_copy.pop("same_day_revisions", [])
    if new_copy != old_copy:
        errors.append("same_day_original_close_audit_rewritten")
    if (not isinstance(old_revisions, list) or not isinstance(new_revisions, list)
            or new_revisions[:-1] != old_revisions or len(new_revisions) != len(old_revisions) + 1
            or not isinstance(new_revisions[-1], dict)):
        return errors + ["same_day_revision_audit_missing_or_rewritten"]
    revision = new_revisions[-1]
    if revision.get("previous_registry_blob_sha") != source_sha:
        errors.append("same_day_revision_baseline_sha_mismatch")
    if revision.get("previous_generated_at") != previous.get("generated_at"):
        errors.append("same_day_revision_parent_time_mismatch")
    if not isinstance(revision.get("reason"), str) or len(revision["reason"].strip()) < 15:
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
    prev_trends, new_trends = previous.get("trends"), proposed.get("trends")
    if not isinstance(prev_trends, list) or not isinstance(new_trends, list) or (
            not all(isinstance(t, dict) for t in prev_trends + new_trends)):
        return errors + ["same_day_trends_invalid"]
    prev_by_id = {t.get("episode_id"): t for t in prev_trends}
    new_by_id = {t.get("episode_id"): t for t in new_trends}
    previous_industry_by_code = _industry_baseline(prev_trends)
    if (len(prev_by_id) != len(prev_trends) or len(new_by_id) != len(new_trends)
            or list(new_by_id) != [eid for eid in prev_by_id if eid in new_by_id]):
        return errors + ["same_day_episode_set_or_order_changed"]
    exits = revision.get("exits", [])
    errors.extend(_exit_review_errors(prev_by_id, new_by_id, exits, day, day))
    changes = revision.get("changes", [])
    if (not isinstance(changes, list) or not (changes or exits)
            or not all(isinstance(x, dict) for x in changes)):
        return errors + ["same_day_changes_missing"]
    change_by_id = {x.get("episode_id"): x for x in changes}
    if len(change_by_id) != len(changes):
        errors.append("same_day_duplicate_changes")
    allowed_fields = {
        "market_state", "in_new_position_priority", "priority_exclusion_reason", "change_reason",
        "last_verified_trade_date", "contrary_evidence",
        "supporting_evidence", "confirmation_audit", "industry_assessments",
        "industry_codes", "industry_names",
        "state_history", "d123_stage", "d123_trigger_trade_date", "d123_decision",
        "d123_decision_trade_date", "d123_backfill_audit",
    }
    changed_ids = set()
    for eid, cur in new_by_id.items():
        old = prev_by_id[eid]
        # Scores can move an otherwise untouched theme. The publication gate
        # checks these derived ranks independently against the bound market data.
        old = {k: v for k, v in old.items() if k != "priority_rank"}
        cur = {k: v for k, v in cur.items() if k != "priority_rank"}
        if old == cur:
            continue
        changed_ids.add(eid)
        if old.get("trend_name") != cur.get("trend_name") or (
                old.get("first_seen_trade_date") != cur.get("first_seen_trade_date")):
            errors.append(str(eid) + ":same_day_identity_changed")
        if any(old.get(key) != cur.get(key) for key in (set(old) | set(cur)) - allowed_fields):
            errors.append(str(eid) + ":same_day_protected_fields_changed")
        orig_history, now_history = old.get("state_history"), cur.get("state_history")
        if not isinstance(orig_history, list) or not isinstance(now_history, list) or (
                now_history[:len(orig_history)] != orig_history):
            errors.append(str(eid) + ":history_rewritten")
        elif (len(now_history) != len(orig_history) + 1
                or not isinstance(now_history[-1], dict)
                or now_history[-1].get("event") != "same_day_revision"
                or now_history[-1].get("trade_date") != day
                or now_history[-1].get("from") != old.get("market_state")
                or now_history[-1].get("to") != cur.get("market_state")):
            errors.append(str(eid) + ":same_day_history_event_missing")
        if cur.get("market_state") not in TRACK or cur.get("lifecycle_status") == "已失效":
            errors.append(str(eid) + ":same_day_invalid_market_or_priority")
        issue = selection_error(cur)
        if issue:
            errors.append(f"{eid}:same_day_{issue}")
        if cur.get("trend_state") != old.get("trend_state"):
            errors.append(str(eid) + ":same_day_industry_stage_changed")
        audit = cur.get("confirmation_audit") or {}
        if audit.get("decision_state") != cur.get("market_state"):
            errors.append(str(eid) + ":same_day_research_decision_mismatch")
        errors.extend(_research_audit_errors(cur, day, old))
        phase_changed = any(cur.get(key) != old.get(key) for key in
                            ("d123_stage", "d123_trigger_trade_date",
                             "d123_decision", "d123_decision_trade_date",
                             "d123_backfill_audit"))
        if phase_changed:
            errors.append(str(eid) + ":same_day_d123_stage_or_verdict_changed")
        errors.extend(_container_errors(cur, old))
        assessments = cur.get("industry_assessments")
        # Corrections may remove audited industries, never add, reorder or rename them.
        codes = cur.get("industry_codes") or []
        survivors = [r for r in old.get("industry_assessments") or []
                     if r["industry_code"] in codes or not industry_tracking_active(r)]
        kept = [(r["industry_code"], r["industry_name"]) for r in survivors]
        if (not isinstance(assessments, list) or len(assessments) != len(kept)
                or codes != [c for c, _ in kept] or cur.get("industry_names") != [n for _, n in kept]
                or kept != [(r.get("industry_code"), r.get("industry_name"))
                            for r in assessments if isinstance(r, dict)]):
            errors.append(str(eid) + ":same_day_sw3_assessments_invalid")
        else:
            for row in assessments:
                prior_row = previous_industry_by_code.get(row.get("industry_code")) if isinstance(row, dict) else None
                frozen_exit = (prior_row is not None
                               and not industry_tracking_active(prior_row) and row == prior_row)
                if not isinstance(row, dict) or (row.get("evidence_trade_date") != day and not frozen_exit) or (
                        row.get("market_state") not in TRACK):
                    errors.append(str(eid) + ":same_day_sw3_assessments_invalid")
                    break
                errors.extend(validate_industry_lifecycle(
                    row, previous_industry_by_code.get(row.get("industry_code")),
                    day, same_day=True
                ))
        if cur.get("surge_followup") != old.get("surge_followup"):
            errors.append(str(eid) + ":same_day_surge_history_rewritten")
        info = change_by_id.get(eid)
        if not isinstance(info, dict) or info.get("from") != old.get("market_state") or (
                info.get("to") != cur.get("market_state")):
            errors.append(str(eid) + ":same_day_change_not_audited")
            continue
        evidence = info.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(
                _valid_evidence(e, day) and e["trade_date"] == day for e in evidence):
            errors.append(str(eid) + ":same_day_revision_evidence_insufficient")
            continue
        if len(evidence) == 1 and not (
                evidence[0].get("exit_reason_code") == RECOVERY_TIMEOUT
                and cur.get("market_state") == old.get("market_state")
                and cur.get("in_new_position_priority") == old.get("in_new_position_priority")
                and assessments == survivors):
            errors.append(str(eid) + ":same_day_revision_evidence_insufficient")
        errors.extend(_industry_review_errors(old, evidence, day, now=cur, same_day=True))
        if not isinstance(info.get("reason"), str) or len(info["reason"].strip()) < 15:
            errors.append(str(eid) + ":same_day_change_reason_missing")
        if cur.get("market_state") != old.get("market_state"):
            if STATES[cur["market_state"]] > STATES[old["market_state"]]:
                # An intraday correction to a stronger market state cannot
                # bypass the same independent structure/participation gate.
                if not _market_state_evidence(evidence, "SUPPORT", "0000-00-00",
                                              require_confirmation=cur["market_state"] == "趋势确认",
                                              commodity=cur.get("trend_basis") == "COMMODITY"):
                    errors.append(str(eid) + ":same_day_upgrade_without_market_evidence")
            elif old.get("market_state") == "趋势确认":
                if not _market_state_evidence(evidence, "COUNTER", "0000-00-00",
                                              commodity=old.get("trend_basis") == "COMMODITY"):
                    errors.append(str(eid) + ":same_day_confirmed_downgrade_without_market_counter")
            elif not (any(e["direction"] == "COUNTER" and e["dimension"] == "MARKET_STRUCTURE"
                          for e in evidence) and any(
                              e["direction"] == "COUNTER" and
                              e["dimension"] in {"INDUSTRY_FUNDAMENTALS", "SUPPLY_DEMAND",
                                                 "MARKET_BREADTH", "RELATIVE_STRENGTH"}
                              for e in evidence)):
                errors.append(str(eid) + ":same_day_candidate_downgrade_without_counter")
        if (cur.get("supporting_evidence") or [])[:len(old.get("supporting_evidence") or [])] != (
                old.get("supporting_evidence") or []):
            errors.append(str(eid) + ":same_day_original_evidence_rewritten")
    if set(change_by_id) != changed_ids:
        errors.append("same_day_audit_coverage_mismatch")
    if proposed.get("invalidated_history") != previous.get("invalidated_history") or (
            proposed.get("recheck_queue") != previous.get("recheck_queue")):
        errors.append("same_day_close_history_or_queue_rewritten")
    if not errors:
        errors.extend(_confirmation_errors(proposed, prev_by_id, change_by_id, sector_audit))
    return errors



def validate(previous, proposed, source_sha, snapshot=None, sector_audit=None):
    """Fail closed on unsupported updates or unreviewed exits."""
    errors = _migration_errors(previous, proposed, source_sha, snapshot, sector_audit)
    if not errors:
        errors.extend(_industry_outcome_errors(previous, proposed))
        try:
            check_research_reasons(previous, proposed)
        except ValueError as exc:
            errors.append(str(exc))
        for theme in proposed["trends"]:
            if theme.get("in_new_position_priority") is True and not (
                    isinstance(theme.get("change_reason"), str) and theme["change_reason"].strip()):
                errors.append(f"{theme['episode_id']}:priority_selection_unexplained")
    return errors


def _migration_errors(previous, proposed, source_sha, snapshot, sector_audit):
    errors = []
    before, day = previous.get("trade_date"), proposed.get("trade_date")
    for registry in (previous, proposed):
        scan = registry.get("scan_audit") or {}
        if (scan.get(CONTRACT_FIELD) != ACTIVE_RESEARCH_CONTRACT
                or scan.get("sw3_lifecycle_contract") != SW3_CONTRACT):
            return ["independent_active_contract_required"]
    if sector_audit is not None and not _optional_sector_audit_valid(sector_audit, day):
        return ["sector_audit_invalid"]
    if isinstance(before, str) and before == day:
        return _same_day_revision_errors(canonical_registry(previous), canonical_registry(proposed), source_sha,
                                         snapshot=snapshot, sector_audit=sector_audit)
    if previous.get("schema_version") != 2 or proposed.get("schema_version") != 2:
        errors.append("schema_version_mismatch")
    if previous.get("result_kind") != "a_share_trend_registry" or proposed.get("result_kind") != "a_share_trend_registry":
        errors.append("result_kind_mismatch")
    if previous.get("status") != "COMPLETE" or proposed.get("status") != "COMPLETE":
        errors.append("registry_not_complete")
    if not isinstance(before, str) or not DAY.fullmatch(before) or not isinstance(day, str) or not DAY.fullmatch(day):
        return errors + ["invalid_trade_dates"]
    if not isinstance(source_sha, str) or not SHA.fullmatch(source_sha):
        return errors + ["invalid_previous_blob_sha"]
    if snapshot is not None and (snapshot.get("trade_date") != day or
                                 snapshot.get("point_in_time_eligible") is not True or
                                 snapshot.get("auxiliary_only") is not True):
        errors.append("snapshot_invalid")
    scan = proposed.get("scan_audit") or {}
    if scan.get("full_market_scan_completed") is not True:
        errors.append("full_market_scan_incomplete")
    gate = scan.get("state_migration_gate") or {}
    if gate.get("previous_registry_blob_sha") != source_sha or gate.get("previous_registry_trade_date") != before or gate.get("current_trade_date") != day:
        errors.append("baseline_sha_or_date_not_frozen")
    if not isinstance(proposed.get("trends"), list) or not isinstance(previous.get("trends"), list):
        return errors + ["trends_not_list"]
    if not all(isinstance(t, dict) for t in previous["trends"] + proposed["trends"]):
        return errors + ["invalid_trend_entry"]
    try:
        previous, expected_archive = active_baseline(previous)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return errors + ["active_baseline_invalid:" + str(exc)]
    if gate.get(ARCHIVE_FIELD) != expected_archive:
        errors.append("active_baseline_archive_mismatch")
    names = [t.get("trend_name") for t in proposed["trends"]]
    ids = [t.get("episode_id") for t in proposed["trends"]]
    if not all(isinstance(n, str) and n for n in names) or len(set(names)) != len(names):
        errors.append("duplicate_or_missing_trend_names")
    if not all(isinstance(n, str) and n for n in ids) or len(set(ids)) != len(ids):
        errors.append("duplicate_or_missing_episode_ids")

    if not isinstance(before, str) or not isinstance(day, str) or day <= before or gate.get("mode") != "full_close":
        errors.append("invalid_close_mode")
    prior_by_id = {t.get("episode_id"): t for t in previous["trends"]}
    curr_by_id = {t.get("episode_id"): t for t in proposed["trends"]}
    previous_industry_by_code = _industry_baseline(previous["trends"])
    if len(prior_by_id) != len(previous["trends"]):
        errors.append("duplicate_previous_episode_id")
    if any(not tracking(item) for item in previous["trends"]):
        errors.append("previous_contains_nontracking_theme")
    reviews = gate.get("reviews", [])
    if not isinstance(reviews, list) or not all(isinstance(r, dict) for r in reviews):
        return errors + ["reviews_not_list"]
    by_id = {r.get("episode_id"): r for r in reviews}
    if len(by_id) != len(reviews):
        errors.append("duplicate_review_episode_id")
    continued = prior_by_id.keys() & curr_by_id.keys()
    if set(by_id) != continued:
        errors.append("active_review_coverage_mismatch")
    errors.extend(_exit_review_errors(prior_by_id, curr_by_id, gate.get("exits", []), before, day))
    for episode in continued:
        prior = prior_by_id[episode]
        now = curr_by_id[episode]
        review = by_id.get(episode) or {}
        name = prior.get("trend_name")
        if now.get("trend_name") != name or now.get("first_seen_trade_date") != prior.get("first_seen_trade_date"):
            errors.append(f"{episode}:identity_changed")
        earlier = prior.get("state_history")
        current = now.get("state_history")
        if not isinstance(earlier, list) or not isinstance(current, list) or current[:len(earlier)] != earlier:
            errors.append(f"{episode}:history_rewritten")
            tail = []
        else:
            tail = current[len(earlier):]
        m0, m1 = prior.get("market_state"), now.get("market_state")
        t0, t1 = prior.get("trend_state"), now.get("trend_state")
        l0, l1 = prior.get("lifecycle_status"), now.get("lifecycle_status")
        if m0 not in STATES or m1 not in STATES or t0 not in T_STATES or t1 not in T_STATES:
            errors.append(f"{episode}:invalid_state")
            continue
        changed = (m0, t0, l0) != (m1, t1, l1)
        if review.get("decision") != ("CHANGE" if changed else "HOLD") or (
            review.get("previous_market_state"), review.get("proposed_market_state"),
            review.get("previous_trend_state"), review.get("proposed_trend_state")
        ) != (m0, m1, t0, t1):
            errors.append(f"{episode}:review_state_mismatch")
        if not isinstance(review.get("reason"), str) or len(review["reason"].strip()) < 12:
            errors.append(f"{episode}:review_reason_missing")
        if changed:
            if m0 != m1 and not any(isinstance(h, dict) and h.get("trade_date") == day and h.get("from") == m0 and h.get("to") == m1 for h in tail):
                errors.append(f"{episode}:market_history_missing")
            if t0 != t1 and not any(isinstance(h, dict) and h.get("trade_date") == day and h.get("from") == t0 and h.get("to") == t1 for h in tail):
                errors.append(f"{episode}:industry_history_missing")
            if l0 != l1 and not any(isinstance(h, dict) and h.get("trade_date") == day for h in tail):
                errors.append(f"{episode}:lifecycle_history_missing")
        facts = review.get("evidence", [])
        if not isinstance(facts, list):
            facts = []
            errors.append(f"{episode}:invalid_evidence")
        qualified = [e for e in facts if _valid_evidence(e, day)]
        if len(qualified) != len(facts):
            errors.append(f"{episode}:unverifiable_evidence")
        errors.extend(_industry_review_errors(prior, qualified, day, now=now))
        if changed and not any(e["trade_date"] > before for e in qualified):
            errors.append(f"{episode}:no_fresh_evidence")
        if (t0 != t1 and T_STATE_RANK[t1] < T_STATE_RANK[t0]) or (l1 == "已失效" and l0 != l1):
            if not any(e["direction"] == "COUNTER" and e["trade_date"] > before and
                       e["impact"] in {"STRUCTURAL", "CRITICAL"} and
                       e["dimension"] in {"COMMODITY_ANCHOR", "INDUSTRY_FUNDAMENTALS", "SUPPLY_DEMAND", "MAJOR_CATALYST"}
                       for e in qualified):
                errors.append(f"{episode}:industry_downgrade_without_primary_counter")
        if m0 != m1:
            direction = "COUNTER" if STATES[m1] < STATES[m0] else "SUPPORT"
            if not _market_state_evidence(qualified, direction, before,
                                          require_confirmation=m1 == "趋势确认",
                                          commodity=(prior.get("trend_basis") == "COMMODITY"
                                                     if direction == "COUNTER" else
                                                     now.get("trend_basis") == "COMMODITY")):
                errors.append(f"{episode}:market_change_without_independent_evidence")
    # Every current observation/candidate/confirmed episode is reviewed at the
    # same Beijing cutoff.
    for theme in proposed["trends"]:
        prior = prior_by_id.get(theme.get("episode_id"))
        errors.extend(_research_audit_errors(theme, day, prior))
        errors.extend(_surge_review_errors(theme, prior, day))
        errors.extend(_d123_stage_errors(theme, prior, day))
        errors.extend(_container_errors(theme, prior))
    # Independent SW3-level routing audit.
    # This checks the presence, identity and provenance of each independent
    # industry decision; it does NOT automatically confirm stock-price trends.
    for theme in proposed["trends"]:
        episode = theme.get("episode_id")
        assessments = theme.get("industry_assessments")
        codes, names = theme.get("industry_codes"), theme.get("industry_names")
        if theme.get("market_state") == "观察" and not assessments:
            # First-day discovery can be researched without claiming that
            # tentative sector relationships are already verified.
            if theme.get("in_new_position_priority") is True:
                errors.append(f"{episode}:observation_in_priority")
            continue
        if not isinstance(assessments, list) or not isinstance(codes, list) or not isinstance(names, list):
            errors.append(f"{episode}:sw3_assessments_missing")
            continue
        pairs = [(x.get("industry_code"), x.get("industry_name"))
                 for x in assessments if isinstance(x, dict)]
        if (len(pairs) != len(assessments) or len(pairs) != len(codes) or
            len(set(pairs)) != len(pairs) or
            set(pairs) != set(zip(codes, names))):
            errors.append(f"{episode}:sw3_route_or_identity_mismatch")
        for row in assessments:
            if not isinstance(row, dict):
                continue
            code = row.get("industry_code")
            if (row.get("benefit_level") not in {"CORE", "DIRECT", "RELATED", "UNVERIFIED"} or
                row.get("market_state") not in TRACK or
                row.get("evidence_trade_date") != day or
                not isinstance(row.get("benefit_reason"), str) or
                len(row["benefit_reason"].strip()) < 12 or
                not isinstance(row.get("market_reason"), str) or
                len(row["market_reason"].strip()) < 12):
                errors.append(f"{episode}:{code}:sw3_independent_evidence_missing")
            errors.extend(validate_industry_lifecycle(
                row, previous_industry_by_code.get(code), day
            ))
        issue = selection_error(theme)
        if issue:
            errors.append(f"{episode}:{issue}")

    for item in proposed["trends"]:
        episode = item.get("episode_id")
        if item.get("market_state") not in TRACK or item.get("lifecycle_status") == "已失效":
            errors.append(f"{episode}:nontracking_persisted")
        if item.get("trend_basis") not in (None, "A_SHARE", "COMMODITY"):
            errors.append(f"{episode}:invalid_trend_basis")
        if item.get("trend_basis") == "COMMODITY":
            anchor = item.get("commodity_anchor")
            if (not isinstance(anchor, dict) or
                not isinstance(anchor.get("instrument"), str) or
                not isinstance(anchor.get("price_basis"), str) or
                not isinstance(anchor.get("trade_date"), str) or
                not DAY.fullmatch(anchor["trade_date"]) or
                anchor["trade_date"] > day or
                not isinstance(anchor.get("source"), str) or
                not SOURCE.fullmatch(anchor["source"]) or
                not isinstance(anchor.get("trend_reason"), str) or
                len(anchor["trend_reason"].strip()) < 12):
                errors.append(f"{episode}:commodity_anchor_missing")
        if item.get("trend_state") not in T_STATES:
            errors.append(f"{episode}:invalid_state")
        if episode in prior_by_id:
            continue
        old_same_name = next(
            (t for t in previous["trends"] if t.get("trend_name") == item.get("trend_name")), None)
        if old_same_name is not None:
            errors.append(f"{episode}:active_cycle_restarted")
        name = item.get("trend_name")
        if item.get("d123_stage") != "D1":
            errors.append(f"{episode}:new_cycle_must_start_d1")
        if (item.get("first_seen_trade_date") != day or
                episode != episode_key(name, day) or
                not isinstance(item.get("state_history"), list) or
                not any(isinstance(h, dict) and h.get("trade_date") == day for h in item["state_history"])):
            errors.append(f"{episode}:new_cycle_identity_or_date_invalid")
        if not isinstance(item.get("supporting_evidence"), list) or not item["supporting_evidence"]:
            errors.append(f"{episode}:new_cycle_without_evidence")
        if item.get("market_state") == "趋势确认":
            # Newly confirmed names need separate first-confirmation support,
            # and a matching new-episode review (excluded from old HOLD coverage).
            new_reviews = gate.get("new_confirmation_reviews") or []
            review = next((r for r in new_reviews if r.get("episode_id") == episode), None)
            by_id[episode] = review
            facts = review.get("evidence", []) if isinstance(review, dict) else []
            qualified = [e for e in facts if _valid_evidence(e, day)]
            if len(facts) != len(qualified) or not _market_state_evidence(
                    qualified, "SUPPORT", before, True, commodity=item.get("trend_basis") == "COMMODITY"):
                errors.append(f"{episode}:new_confirmation_without_independent_evidence")
    if not errors:
        errors.extend(_confirmation_errors(proposed, prior_by_id, by_id, sector_audit))
    return errors
