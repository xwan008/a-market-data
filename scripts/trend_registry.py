#!/usr/bin/env python3
"""Active trend continuity and evidence-backed exit validation."""
import re
from datetime import datetime, timezone, timedelta

try:
    from scripts.industry_lifecycle import validate_industry_lifecycle, industry_route_confirmed, industry_tracking_active, industry_review_records
    from scripts.trend_research_boundary import CONTRACT as ACTIVE_RESEARCH_CONTRACT, CONTRACT_FIELD, ARCHIVE_FIELD, active_baseline
except ModuleNotFoundError:
    from industry_lifecycle import validate_industry_lifecycle, industry_route_confirmed, industry_tracking_active, industry_review_records
    from trend_research_boundary import CONTRACT as ACTIVE_RESEARCH_CONTRACT, CONTRACT_FIELD, ARCHIVE_FIELD, active_baseline

STATES = {"失效": 0, "高潮/衰退": 1, "观察": 2, "新异动": 2,
          "候选趋势": 3, "趋势确认": 4}
T_STATES = {"T0", "T1", "T2", "待核验"}
T_STATE_RANK = {"待核验": 0, "T0": 1, "T1": 2, "T2": 3}
DIMENSIONS = {"COMMODITY_ANCHOR", "INDUSTRY_FUNDAMENTALS", "MARKET_STRUCTURE",
              "MARKET_BREADTH", "RELATIVE_STRENGTH", "SUPPLY_DEMAND",
              "MAJOR_CATALYST"}
SOURCE = re.compile(r"^(https?://\S+|(?:data|research)/[\w./-]+)$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")



TRACK = {"趋势确认", "候选趋势", "观察"}
MARKET = {"趋势确认", "候选趋势", "观察", "新异动", "高潮/衰退", "失效"}
SHA = re.compile(r"^[0-9a-f]{40}$")

def _industry_route_eligible(row):
    return industry_route_confirmed(row)


def _confirmed_sw3_assessments(theme):
    return [
        row for row in (theme.get("industry_assessments") or [])
        if _industry_route_eligible(row)
    ]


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
    if not isinstance(e, dict):
        return False
    day = e.get("trade_date")
    window = e.get("window_trading_days")
    return (
        e.get("dimension") in DIMENSIONS
        and e.get("direction") in {"SUPPORT", "COUNTER"}
        and e.get("impact") in {"NORMAL", "STRUCTURAL", "CRITICAL"}
        and isinstance(day, str) and DAY.fullmatch(day) is not None
        and day <= after_day
        and isinstance(e.get("source"), str) and SOURCE.fullmatch(e["source"]) is not None
        and isinstance(e.get("finding"), str) and len(e["finding"].strip()) >= 10
        and not (day >= "2026-11-10" and _pseudo_counter_gap(e))
        and not (day == after_day and day >= "2026-11-18"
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
    participation. Data verification and contradiction appraisal remain model
    research responsibilities, not promises of this metadata gate.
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
RESEARCH_GATE_FROM = "2026-10-27"
INDUSTRY_ROUTE_FROM = "2026-11-23"
SW3_CONTRACT = "SW3_V1"

def _sw3_enabled(registry):
    scan = registry.get("scan_audit") if isinstance(registry, dict) else None
    return (
        isinstance(registry, dict)
        and registry.get("trade_date", "") >= INDUSTRY_ROUTE_FROM
        and isinstance(scan, dict)
        and scan.get("sw3_lifecycle_contract") == SW3_CONTRACT
    )

BEIJING = timezone(timedelta(hours=8))



# Foreign-market price closes are asynchronous with the Beijing 18:30 cutoff.
# Requiring a foreign *same-calendar-day* settlement would systematically
# erase eligible trends. This only verifies shape / point-in-time provenance;
# the research model still has to judge the economic and price evidence.
COMMODITY_REVIEW_FROM = "2026-10-29"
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
    if item.get("trend_basis") != "COMMODITY" or day < COMMODITY_REVIEW_FROM:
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
    if day >= "2026-11-18":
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
    if day >= "2026-11-10":
        for evidence in item.get("contrary_evidence") or []:
            if (isinstance(evidence, dict)
                    and evidence.get("trade_date", "") >= "2026-11-10"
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

    Market-state monitoring continues separately after a D3 verdict. A historical
    D3 reconstruction is permitted only when an actual published close records
    the non-confirmed/confirmed state; never manufacture a historical matrix.
    """
    episode = item.get("episode_id", "unknown")
    stage = item.get("d123_stage")
    prior_stage = previous.get("d123_stage") if isinstance(previous, dict) else None
    if stage is None and prior_stage is None:
        if (previous is None and day >= "2026-10-28" and
                (item.get("confirmation_audit") or {}).get("discovery_basis") == "ONE_DAY_SURGE"):
            return [f"{episode}:d123_stage_missing"]
        return []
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
    if stage == "D1" and decision == "CONFIRMED" and (
            item.get("initial_discovery_basis", (item.get("confirmation_audit") or {}).get("discovery_basis")) == "ONE_DAY_SURGE"
            or item.get("market_state") != "趋势确认"):
        errors.append(f"{episode}:d123_day_one_surge_cannot_confirm")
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
    if prior_stage is None:
        if stage == "D1":
            if day >= "2026-10-28":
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
            if (not isinstance(backfill, dict) or
                    backfill.get("asof_trade_date") != day or
                    backfill.get("basis") != "FORMAL_REGISTRY_SESSION_HISTORY" or
                    backfill.get("first_formal_trade_date") != item.get("first_seen_trade_date") or
                    backfill.get("first_formal_trade_date") != trigger or
                    not isinstance(backfill.get("source"), str) or
                    SOURCE.fullmatch(backfill["source"]) is None or
                    not isinstance(backfill.get("review_gap"), str) or
                    len(backfill["review_gap"].strip()) < 12):
                errors.append(f"{episode}:d123_legacy_backfill_provenance_missing")
            history = item.get("state_history") or []
            sessions = {day}
            for row in history:
                if isinstance(row, dict):
                    dt = row.get("trade_date")
                    if isinstance(dt, str) and DAY.fullmatch(dt) and (
                            isinstance(trigger, str) and trigger <= dt <= day):
                        sessions.add(dt)
            required = {"D2": 2, "D3": 3}.get(stage, 1)
            if len(sessions) < required or trigger not in sessions:
                errors.append(f"{episode}:d123_legacy_sessions_insufficient")
            if stage == "D3":
                # Ground retrospective yes/no strictly in the *published* D3
                # market-state record, never in a guessed follow-up result.
                third = sorted(sessions)[2] if len(sessions) >= 3 else None
                state_rows = [x for x in history if isinstance(x, dict) and
                              x.get("trade_date") == decision_day]
                hist_state = state_rows[-1].get("to") if state_rows else None
                if (third != decision_day or
                        not isinstance(backfill, dict) or
                        backfill.get("d3_published_market_state") != hist_state or
                        not isinstance(backfill.get("d3_registry_commit_sha"), str) or
                        SHA.fullmatch(backfill["d3_registry_commit_sha"]) is None or
                        hist_state not in TRACK or
                        (decision == "CONFIRMED") != (hist_state == "趋势确认")):
                    errors.append(f"{episode}:d123_legacy_d3_verdict_unsubstantiated")
            elif decision == "CONFIRMED" and decision_day != day:
                errors.append(f"{episode}:d123_legacy_d2_verdict_unsubstantiated")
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


def _d123_terminal_exit_errors(review, prior, day):
    """D3 research timeout is not a fabricated market-structure invalidation."""
    episode = prior.get("episode_id", "unknown")
    errors = []
    old_stage, old_decision = prior.get("d123_stage"), prior.get("d123_decision")
    if not ((old_stage == "D2" and old_decision == "PENDING") or
            (old_stage == "D3" and old_decision == "NOT_CONFIRMED")):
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
    if old_stage == "D3" and virtual.get("d123_decision_trade_date") != prior.get("d123_decision_trade_date"):
        errors.append(f"{episode}:d3_timeout_legacy_verdict_rewritten")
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



def tracking(item):
    return item.get("market_state") in TRACK and item.get("lifecycle_status") != "已失效"


def episode_key(name, first_seen):
    return f"{name}#{first_seen}"




def _same_day_revision_errors(previous, proposed, source_sha, snapshot=None, sector_audit=None):
    """Allow today's corrected publication, without replaying D1/D2 or erasing history.

    A revision is of today's *same* published episodes, not a new close or a
    second discovery run. Additions/exits need a new independent discovery
    checkpoint and are deliberately not covered by this correction path.
    """
    import copy
    # Same-day repair of an independently frozen discovery that an old D3
    # clean-up incorrectly deferred: additions require a separate strict Gate.
    prev_entries = previous.get("trends")
    next_entries = proposed.get("trends")
    if isinstance(prev_entries, list) and isinstance(next_entries, list) and (
            [x.get("episode_id") for x in prev_entries if isinstance(x, dict)] !=
            [x.get("episode_id") for x in next_entries if isinstance(x, dict)]):
        return _same_day_frozen_d1_correction_errors(
            previous, proposed, source_sha, snapshot, sector_audit)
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
    if sector_audit is not None and not _optional_sector_audit_valid(sector_audit, day):
        errors.append("sector_audit_invalid")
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
    if revision.get("industry_review_results") is not None:
        # A corrected deterministic lifecycle interpretation does not change
        # the original research, session history, market states or ranking.
        old_body, new_body = copy.deepcopy(previous), copy.deepcopy(proposed)
        old_body.pop("generated_at", None)
        new_body.pop("generated_at", None)
        old_body["scan_audit"].pop("same_day_revisions", None)
        new_body["scan_audit"].pop("same_day_revisions", None)
        if old_body != new_body or revision.get("changes") != []:
            errors.append("industry_review_revision_changed_original_research")
        if revision.get("industry_review_results") != industry_review_records(previous):
            errors.append("industry_review_revision_results_mismatch")
        if not _sw3_enabled(previous):
            errors.append("industry_review_revision_requires_industry_lifecycle")
        return errors
    sw3_enabled = _sw3_enabled(proposed)
    if _sw3_enabled(previous) != sw3_enabled:
        errors.append("same_day_sw3_contract_cannot_change")
    prev_trends, new_trends = previous.get("trends"), proposed.get("trends")
    if not isinstance(prev_trends, list) or not isinstance(new_trends, list) or (
            not all(isinstance(t, dict) for t in prev_trends + new_trends)):
        return errors + ["same_day_trends_invalid"]
    prev_by_id = {t.get("episode_id"): t for t in prev_trends}
    new_by_id = {t.get("episode_id"): t for t in new_trends}
    previous_industry_by_code = {}
    for theme in prev_trends:
        for row in theme.get("industry_assessments", []) or []:
            if isinstance(row, dict) and row.get("industry_code"):
                previous_industry_by_code.setdefault(row["industry_code"], row)
    if (len(prev_by_id) != len(prev_trends) or len(new_by_id) != len(new_trends)
            or set(prev_by_id) != set(new_by_id)
            or list(prev_by_id) != list(new_by_id)):
        return errors + ["same_day_episode_set_or_order_changed"]
    changes = revision.get("changes")
    if not isinstance(changes, list) or not changes or not all(isinstance(x, dict) for x in changes):
        return errors + ["same_day_changes_missing"]
    change_by_id = {x.get("episode_id"): x for x in changes}
    if len(change_by_id) != len(changes):
        errors.append("same_day_duplicate_changes")
    allowed_fields = {
        "market_state", "in_new_position_priority", "priority_exclusion_reason", "change_reason",
        "invalidation_condition", "last_verified_trade_date", "contrary_evidence",
        "supporting_evidence", "confirmation_audit", "industry_assessments",
        "state_history", "d123_stage", "d123_trigger_trade_date", "d123_decision",
        "d123_decision_trade_date", "d123_backfill_audit",
    }
    changed_ids = set()
    for eid, old in prev_by_id.items():
        cur = new_by_id[eid]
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
        if not sw3_enabled:
            if (cur.get("market_state") == "观察" and cur.get("in_new_position_priority") is True
                    or cur.get("market_state") != "趋势确认" and cur.get("in_new_position_priority") is True):
                errors.append(str(eid) + ":same_day_invalid_market_or_priority")
        else:
            has_eligible = bool(_confirmed_sw3_assessments(cur)) and cur.get("lifecycle_status") != "已失效"
            if cur.get("in_new_position_priority") is True and not has_eligible:
                errors.append(str(eid) + ":same_day_industry_priority_ineligible")
            if has_eligible and cur.get("in_new_position_priority") is not True and (
                    not isinstance(cur.get("priority_exclusion_reason"), str)
                    or len(cur["priority_exclusion_reason"].strip()) < 12):
                errors.append(str(eid) + ":same_day_industry_priority_exclusion_unexplained")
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
            historical_fix = (
                day == "2026-10-27" and
                old.get("d123_stage") == "POST_D3" and
                old.get("d123_decision") == "UNVERIFIED" and
                cur.get("d123_stage") == "D3" and
                cur.get("d123_decision") in {"CONFIRMED", "NOT_CONFIRMED"} and
                cur.get("d123_trigger_trade_date") == old.get("d123_trigger_trade_date"))
            if old.get("d123_stage") is None or historical_fix:
                errors.extend(_d123_stage_errors(cur, None, day))
            else:
                errors.append(str(eid) + ":same_day_d123_stage_or_verdict_changed")
        assessments = cur.get("industry_assessments")
        if not isinstance(assessments, list) or (
                len(assessments) != len(cur.get("industry_codes") or [])):
            errors.append(str(eid) + ":same_day_sw3_assessments_invalid")
        else:
            for row in assessments:
                prior_row = previous_industry_by_code.get(row.get("industry_code")) if isinstance(row, dict) else None
                frozen_exit = (sw3_enabled and prior_row is not None
                               and not industry_tracking_active(prior_row) and row == prior_row)
                if not isinstance(row, dict) or (row.get("evidence_trade_date") != day and not frozen_exit) or (
                        row.get("market_state") not in TRACK):
                    errors.append(str(eid) + ":same_day_sw3_assessments_invalid")
                    break
                if sw3_enabled:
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
        if not isinstance(evidence, list) or len(evidence) < 2 or (
                not all(_valid_evidence(e, day) and e["trade_date"] == day
                        for e in evidence)):
            errors.append(str(eid) + ":same_day_revision_evidence_insufficient")
            continue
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
    if sw3_enabled:
        seen_industries = {}
        for theme in new_trends:
            for row in theme.get("industry_assessments", []) or []:
                if not isinstance(row, dict):
                    continue
                code = row.get("industry_code")
                prior_row = seen_industries.get(code)
                if prior_row is not None and (
                    prior_row.get("market_state") != row.get("market_state")
                    or prior_row.get("industry_lifecycle") != row.get("industry_lifecycle")
                ):
                    errors.append(f"{code}:same_day_cross_theme_industry_state_mismatch")
                else:
                    seen_industries[code] = row
    return errors



def _same_day_frozen_d1_correction_errors(previous, proposed, source_sha,
                                          snapshot=None, sector_audit=None):
    """Strict exception: restore an already independently frozen D1 discovery.

    Never allow a second run of D1/D2, a new research winner, or mutation of the
    original full-close audit. The first publish remains visible in Git history.
    """
    import copy
    errors = []
    day = previous.get("trade_date")
    if not isinstance(day, str) or not DAY.fullmatch(day) or day != proposed.get("trade_date"):
        return ["same_day_d1_invalid_date"]
    if datetime.now(BEIJING).date().isoformat() != day:
        errors.append("same_day_revision_only_allowed_on_trade_date")
    if not isinstance(source_sha, str) or not SHA.fullmatch(source_sha):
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
    if sector_audit is not None and not _optional_sector_audit_valid(sector_audit, day):
        errors.append("sector_audit_invalid")
    old_scan, new_scan = previous.get("scan_audit"), proposed.get("scan_audit")
    if not isinstance(old_scan, dict) or not isinstance(new_scan, dict):
        return errors + ["same_day_scan_audit_missing"]
    if old_scan.get("full_market_scan_completed") is not True or (
            not isinstance(old_scan.get("independent_discovery_frozen_at"), str)):
        errors.append("same_day_original_discovery_not_frozen")
    old_copy, new_copy = copy.deepcopy(old_scan), copy.deepcopy(new_scan)
    old_revisions = old_copy.pop("same_day_revisions", [])
    new_revisions = new_copy.pop("same_day_revisions", [])
    if new_copy != old_copy:
        errors.append("same_day_original_close_audit_rewritten")
    if (not isinstance(old_revisions, list) or not isinstance(new_revisions, list) or
            new_revisions[:-1] != old_revisions or
            len(new_revisions) != len(old_revisions) + 1 or
            not isinstance(new_revisions[-1], dict)):
        return errors + ["same_day_revision_audit_missing_or_rewritten"]
    revision = new_revisions[-1]
    if revision.get("previous_registry_blob_sha") != source_sha:
        errors.append("same_day_revision_baseline_sha_mismatch")
    if revision.get("previous_generated_at") != previous.get("generated_at"):
        errors.append("same_day_revision_parent_time_mismatch")
    if not isinstance(revision.get("reason"), str) or len(revision["reason"].strip()) < 15:
        errors.append("same_day_revision_reason_missing")
    try:
        original_at = datetime.fromisoformat(previous["generated_at"])
        revised_at = datetime.fromisoformat(revision["revised_at"])
        proposed_at = datetime.fromisoformat(proposed["generated_at"])
        if (any(t.tzinfo is None or t.utcoffset() is None
                for t in (original_at, revised_at, proposed_at)) or
                not original_at < revised_at == proposed_at or
                revised_at.astimezone(BEIJING).date().isoformat() != day or
                revised_at > datetime.now(BEIJING)):
            raise ValueError("invalid revision time")
    except (TypeError, ValueError, KeyError, OverflowError):
        errors.append("same_day_revision_time_invalid")
    old_items, next_items = previous.get("trends"), proposed.get("trends")
    if (not isinstance(old_items, list) or not isinstance(next_items, list) or
            not all(isinstance(t, dict) for t in old_items + next_items)):
        return errors + ["same_day_trends_invalid"]
    if len(next_items) <= len(old_items) or next_items[:len(old_items)] != old_items:
        return errors + ["same_day_original_trends_rewritten_or_no_addition"]
    added = next_items[len(old_items):]
    ids = [t.get("episode_id") for t in next_items]
    names = [t.get("trend_name") for t in next_items]
    if len(set(ids)) != len(ids) or len(set(names)) != len(names):
        errors.append("same_day_duplicate_trend_identity")
    if (proposed.get("invalidated_history") != previous.get("invalidated_history") or
            proposed.get("recheck_queue") != previous.get("recheck_queue")):
        errors.append("same_day_close_history_or_queue_rewritten")
    if revision.get("changes") not in ([], None):
        errors.append("same_day_addition_cannot_modify_existing_episodes")
    appended_audits = revision.get("new_episodes")
    if not isinstance(appended_audits, list) or len(appended_audits) != len(added):
        return errors + ["same_day_new_d1_audit_missing"]
    by_audit = {x.get("episode_id"): x for x in appended_audits if isinstance(x, dict)}
    if len(by_audit) != len(added) or set(by_audit) != {t.get("episode_id") for t in added}:
        errors.append("same_day_new_d1_audit_coverage_mismatch")
    original_candidates = old_scan.get("candidate_disposition_audit") or []
    exits = (old_scan.get("state_migration_gate") or {}).get("exits") or []
    for item in added:
        name, eid = item.get("trend_name"), item.get("episode_id")
        audit = by_audit.get(eid) or {}
        independent = next((c for c in original_candidates if isinstance(c, dict) and
                            c.get("candidate_name") == name and
                            c.get("origin") == "MODEL_INDEPENDENT" and
                            c.get("decision") == "D3_EXIT_NEW_TRIGGER_DEFERRED"), None)
        prior_id = audit.get("prior_exited_episode_id")
        prior = next((e for e in exits if isinstance(e, dict) and
                      e.get("episode_id") == prior_id and
                      e.get("exit_reason_code") == "D3_NOT_CONFIRMED"), None)
        final = (prior or {}).get("d123_final_audit") or {}
        if (independent is None or prior is None or
                not isinstance(prior_id, str) or
                prior_id != name + "#" + final.get("d123_trigger_trade_date", "") or
                final.get("d123_decision") != "NOT_CONFIRMED" or
                not isinstance(final.get("d123_decision_trade_date"), str) or
                final["d123_decision_trade_date"] >= day or
                audit.get("original_candidate_name") != name or
                audit.get("original_candidate_origin") != "MODEL_INDEPENDENT" or
                audit.get("original_candidate_decision") != "D3_EXIT_NEW_TRIGGER_DEFERRED" or
                audit.get("initial_independent_discovery_frozen_at") !=
                    old_scan.get("independent_discovery_frozen_at")):
            errors.append(str(eid) + ":same_day_d1_not_frozen_prior_exit")
        if (item.get("episode_id") != episode_key(name, day) or
                item.get("first_seen_trade_date") != day or
                item.get("last_verified_trade_date") != day or
                item.get("market_state") != "观察" or
                item.get("in_new_position_priority") is not False or
                item.get("trend_basis") != "A_SHARE" or
                item.get("lifecycle_status") != "有效" or
                item.get("initial_discovery_basis") != "ONE_DAY_SURGE" or
                item.get("d123_stage") != "D1" or
                item.get("d123_trigger_trade_date") != day or
                item.get("d123_decision") != "PENDING" or
                item.get("d123_decision_trade_date") is not None):
            errors.append(str(eid) + ":same_day_d1_identity_or_qualification_invalid")
        if not isinstance(item.get("supporting_evidence"), list) or (
                not item.get("supporting_evidence")):
            errors.append(str(eid) + ":same_day_d1_evidence_missing")
        facts = audit.get("evidence")
        if (not isinstance(facts, list) or len(facts) < 3 or
                any(not _valid_evidence(f, day) or f.get("trade_date") != day
                    for f in facts) or
                not _market_state_evidence(facts, "SUPPORT", "0000-00-00")):
            errors.append(str(eid) + ":same_day_d1_new_market_evidence_invalid")
        if item.get("d123_trigger_evidence") != (
                facts[0] if isinstance(facts, list) and facts else None):
            errors.append(str(eid) + ":same_day_d1_trigger_audit_mismatch")
        if (not isinstance(item.get("state_history"), list) or
                len(item["state_history"]) != 1 or
                item["state_history"][0].get("trade_date") != day or
                item["state_history"][0].get("from") is not None or
                item["state_history"][0].get("to") != "观察"):
            errors.append(str(eid) + ":same_day_d1_state_history_invalid")
        assessments = item.get("industry_assessments")
        if (not isinstance(assessments, list) or
                len(assessments) != len(item.get("industry_codes") or []) or
                [a.get("industry_name") for a in assessments if isinstance(a, dict)] !=
                    item.get("industry_names") or
                [a.get("industry_code") for a in assessments if isinstance(a, dict)] !=
                    item.get("industry_codes") or
                any(not isinstance(a, dict) or a.get("market_state") != "观察" or
                    a.get("evidence_trade_date") != day for a in assessments)):
            errors.append(str(eid) + ":same_day_d1_industry_mapping_invalid")
        if (independent is not None and
                not set(independent.get("covered_industries") or []).issuperset(
                    item.get("industry_names") or [])):
            errors.append(str(eid) + ":same_day_d1_new_industry_not_discovered")
        errors.extend(_research_audit_errors(item, day, None))
        errors.extend(_d123_stage_errors(item, None, day))
        errors.extend(_surge_review_errors(item, None, day))
    return errors

def validate(previous, proposed, source_sha, snapshot=None, sector_audit=None):
    """Fail closed on unsupported updates or unreviewed exits."""
    errors = []
    before, day = previous.get("trade_date"), proposed.get("trade_date")
    prior_contract = (previous.get("scan_audit") or {}).get(CONTRACT_FIELD)
    active_contract = (proposed.get("scan_audit") or {}).get(CONTRACT_FIELD)
    if active_contract not in (None, ACTIVE_RESEARCH_CONTRACT):
        return ["active_research_contract_unknown"]
    if prior_contract == ACTIVE_RESEARCH_CONTRACT and active_contract != prior_contract:
        return ["active_research_contract_cannot_be_disabled"]
    if isinstance(before, str) and before == day:
        if active_contract != prior_contract:
            return ["active_research_contract_requires_cross_day_close"]
        return _same_day_revision_errors(previous, proposed, source_sha,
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
    if sector_audit is not None and not _optional_sector_audit_valid(sector_audit, day):
        errors.append("sector_audit_invalid")
    scan = proposed.get("scan_audit") or {}
    sw3_enabled = _sw3_enabled(proposed)
    if _sw3_enabled(previous) and not sw3_enabled:
        errors.append("sw3_contract_cannot_be_disabled")
    if scan.get("sw3_lifecycle_contract") not in (None, SW3_CONTRACT):
        errors.append("sw3_contract_unknown")
    if scan.get("sw3_lifecycle_contract") == SW3_CONTRACT and day < INDUSTRY_ROUTE_FROM:
        errors.append("sw3_contract_too_early")
    if scan.get("full_market_scan_completed") is not True:
        errors.append("full_market_scan_incomplete")
    gate = scan.get("state_migration_gate") or {}
    if gate.get("previous_registry_blob_sha") != source_sha or gate.get("previous_registry_trade_date") != before or gate.get("current_trade_date") != day:
        errors.append("baseline_sha_or_date_not_frozen")
    if not isinstance(proposed.get("trends"), list) or not isinstance(previous.get("trends"), list):
        return errors + ["trends_not_list"]
    if not all(isinstance(t, dict) for t in previous["trends"] + proposed["trends"]):
        return errors + ["invalid_trend_entry"]
    if active_contract == ACTIVE_RESEARCH_CONTRACT:
        if not sw3_enabled or not _sw3_enabled(previous):
            return errors + ["active_research_requires_sw3_contract"]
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
    previous_industry_by_code = {}
    for theme in previous["trends"]:
        for row in theme.get("industry_assessments", []) or []:
            if isinstance(row, dict) and row.get("industry_code"):
                previous_industry_by_code.setdefault(row["industry_code"], row)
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
    exits = gate.get("exits", [])
    if not isinstance(exits, list) or not all(isinstance(r, dict) for r in exits):
        return errors + ["exits_not_list"]
    by_exit = {r.get("episode_id"): r for r in exits}
    if len(by_exit) != len(exits):
        errors.append("duplicate_exit_episode_id")
    prior_ids = set(prior_by_id)
    continued = prior_ids & set(curr_by_id)
    departing = prior_ids - set(curr_by_id)
    if set(by_id) != continued:
        errors.append("active_review_coverage_mismatch")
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
        valid = [f for f in evidence if _valid_evidence(f, day)]
        if len(valid) != len(evidence):
            errors.append(f"{episode}:exit_evidence_invalid")
        reason_code = review.get("exit_reason_code")
        if reason_code == "D3_NOT_CONFIRMED" and day >= "2026-10-28":
            errors.extend(_d123_terminal_exit_errors(review, prior, day))
        elif reason_code == "MARKET_INVALIDATED" or (reason_code is None and day < "2026-10-28"):
            if not _market_state_evidence(valid, "COUNTER", before,
                                           require_confirmation=prior.get("trend_basis") == "COMMODITY",
                                           commodity=prior.get("trend_basis") == "COMMODITY"):
                errors.append(f"{episode}:exit_without_independent_market_counter")
        else:
            errors.append(f"{episode}:exit_reason_code_missing_or_invalid")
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
    # same Beijing cutoff. Existing 2026-10-26 registry is not rewritten.
    if day >= RESEARCH_GATE_FROM:
        for theme in proposed["trends"]:
            prior = prior_by_id.get(theme.get("episode_id"))
            errors.extend(_research_audit_errors(theme, day, prior))
            errors.extend(_surge_review_errors(theme, prior, day))
            errors.extend(_d123_stage_errors(theme, prior, day))
            if (day >= "2026-10-28" and theme.get("d123_stage") == "D3" and
                    theme.get("d123_decision") == "NOT_CONFIRMED" and
                    (not sw3_enabled or not _confirmed_sw3_assessments(theme))):
                # The broad theme's D3 may fail while an independently verified
                # CORE/DIRECT SW3 survives. Preserve only its container/route,
                # never revive an otherwise expired broad theme without a child.
                errors.append(f"{theme.get('episode_id')}:d3_not_confirmed_must_exit")
        for episode in continued:
            old, cur = prior_by_id[episode], curr_by_id[episode]
            old_assess = {x.get("industry_code"): x for x in
                          old.get("industry_assessments", []) if isinstance(x, dict)}
            current_assess = {x.get("industry_code"): x for x in
                              cur.get("industry_assessments", []) if isinstance(x, dict)}
            # An individually confirmed SW3 can be downgraded only on evidence
            # for THAT SW3, not on the weakness of an unrelated theme segment.
            for code, row in old_assess.items():
                now_ind = current_assess.get(code)
                if (active_contract == ACTIVE_RESEARCH_CONTRACT
                        and industry_tracking_active(row) and now_ind is None
                        and row.get("market_state") != "趋势确认"):
                    # A live observation/candidate must not disappear without
                    # a real industry decision. A D3 verdict is carried in its
                    # current-day row; an earlier market exit uses the existing
                    # migration evidence contract for the same industry.
                    facts = (by_id.get(episode) or {}).get("evidence") or []
                    counters = [e for e in facts if isinstance(e, dict)
                                and e.get("industry_code") == code
                                and _valid_evidence(e, day)]
                    if not _market_state_evidence(counters, "COUNTER", before):
                        errors.append(f"{episode}:{code}:active_industry_silently_removed")
                if row.get("market_state") != "趋势确认":
                    continue
                if now_ind is None:
                    errors.append(f"{episode}:{code}:confirmed_core_disappeared")
                elif now_ind.get("market_state") != "趋势确认":
                    evidence = (by_id.get(episode) or {}).get("evidence", [])
                    if not isinstance(evidence, list) or not any(
                        e.get("direction") == "COUNTER" and
                        e.get("impact") in {"STRUCTURAL", "CRITICAL"} and
                        e.get("industry_code") == code and
                        e.get("trade_date") > before and
                        _valid_evidence(e, day)
                        for e in evidence if isinstance(e, dict)
                    ):
                        errors.append(f"{episode}:{code}:core_downgrade_without_own_counter")
    # Prospective SW3-level routing audit. No retroactive rewriting of 10/26.
    # This checks the presence, identity and provenance of each independent
    # industry decision; it does NOT automatically confirm stock-price trends.
    if day >= "2026-10-27":
        seen_industries = {}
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
            confirmed = 0
            for row in assessments:
                if not isinstance(row, dict):
                    continue
                code = row.get("industry_code")
                prior_industry = previous_industry_by_code.get(code)
                frozen_exit = (sw3_enabled and prior_industry is not None
                               and not industry_tracking_active(prior_industry)
                               and row == prior_industry)
                if (row.get("benefit_level") not in {"CORE", "DIRECT", "RELATED", "UNVERIFIED"} or
                    row.get("market_state") not in TRACK or
                    (row.get("evidence_trade_date") != day and not frozen_exit) or
                    not isinstance(row.get("benefit_reason"), str) or
                    len(row["benefit_reason"].strip()) < 12 or
                    not isinstance(row.get("market_reason"), str) or
                    len(row["market_reason"].strip()) < 12):
                    errors.append(f"{episode}:{code}:sw3_independent_evidence_missing")
                if sw3_enabled:
                    errors.extend(validate_industry_lifecycle(
                        row, previous_industry_by_code.get(code), day,
                        source_sha=source_sha
                    ))
                if row.get("market_state") == "趋势确认":
                    if row.get("benefit_level") not in {"CORE", "DIRECT"}:
                        errors.append(f"{episode}:{code}:confirmed_without_direct_benefit")
                    elif not sw3_enabled or _industry_route_eligible(row):
                        confirmed += 1
                prior_row = seen_industries.get(code)
                if prior_row is not None and sw3_enabled and (
                    prior_row.get("market_state") != row.get("market_state")
                    or prior_row.get("industry_lifecycle") != row.get("industry_lifecycle")
                ):
                    errors.append(f"{code}:cross_theme_industry_lifecycle_mismatch")
                else:
                    seen_industries[code] = row
            if (theme.get("market_state") == "趋势确认" and confirmed < 1 and
                theme.get("trend_basis") != "COMMODITY"):
                errors.append(f"{episode}:confirmed_without_confirmed_sw3")
            if sw3_enabled:
                has_eligible = bool(_confirmed_sw3_assessments(theme)) and theme.get("lifecycle_status") != "已失效"
                if theme.get("in_new_position_priority") is True and not has_eligible:
                    errors.append(f"{episode}:priority_without_confirmed_industry")
                if has_eligible and theme.get("in_new_position_priority") is not True and (
                        not isinstance(theme.get("priority_exclusion_reason"), str)
                        or len(theme["priority_exclusion_reason"].strip()) < 12):
                    errors.append(f"{episode}:unselected_confirmed_industry_without_reason")

    for item in proposed["trends"]:
        episode = item.get("episode_id")
        if item.get("market_state") not in TRACK or item.get("lifecycle_status") == "已失效":
            errors.append(f"{episode}:nontracking_persisted")
        if not sw3_enabled:
            if item.get("market_state") == "观察" and item.get("in_new_position_priority") is True:
                errors.append(f"{episode}:observation_in_priority")
            if day >= RESEARCH_GATE_FROM and (item.get("in_new_position_priority") is True
                                              and item.get("market_state") != "趋势确认"):
                errors.append(f"{episode}:only_confirmed_priority")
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
            old_exit = by_exit.get(old_same_name.get("episode_id")) or {}
            # Old D3 was truly frozen before this close; the old record was
            # merely retained by a legacy publishing rule. Never reset a
            # currently-active D1/D2 or today's newly expired D3.
            frozen_prior = (old_same_name.get("d123_stage") == "D3" and
                old_same_name.get("d123_decision") == "NOT_CONFIRMED" and
                isinstance(old_same_name.get("d123_decision_trade_date"), str) and
                old_same_name["d123_decision_trade_date"] < day)
            independently_found = any(
                isinstance(c, dict) and c.get("candidate_name") == item.get("trend_name") and
                c.get("origin") == "MODEL_INDEPENDENT"
                for c in (scan.get("candidate_disposition_audit") or []))
            if not (frozen_prior and old_exit.get("exit_reason_code") == "D3_NOT_CONFIRMED"
                    and independently_found and item.get("d123_stage") == "D1"):
                errors.append(f"{episode}:active_cycle_restarted")
        name = item.get("trend_name")
        if active_contract == ACTIVE_RESEARCH_CONTRACT and item.get("d123_stage") != "D1":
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
            facts = review.get("evidence", []) if isinstance(review, dict) else []
            qualified = [e for e in facts if _valid_evidence(e, day)]
            if len(facts) != len(qualified) or not _market_state_evidence(
                    qualified, "SUPPORT", before, True, commodity=item.get("trend_basis") == "COMMODITY"):
                errors.append(f"{episode}:new_confirmation_without_independent_evidence")
    return errors
