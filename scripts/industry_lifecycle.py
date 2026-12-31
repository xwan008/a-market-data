"""Independent SW3 D1-D3 lifecycle validation.

The lifecycle belongs to the independently assessed SW3 industry, not to the
broader theme that happens to contain the industry-benefit relationship.
"""
from __future__ import annotations

import math
import re

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
TRACK = {"趋势确认", "候选趋势", "观察"}
REPAIR_LIMIT = 3
DISCOVERY_BASES = {
    "ONE_DAY_SURGE", "CONTINUING_STRUCTURE",
    "SUSTAINED_FUNDAMENTAL", "COMMODITY_STRUCTURE",
}
CONFIRMATION_DIMENSIONS = {"MARKET_STRUCTURE", "MARKET_BREADTH", "RELATIVE_STRENGTH"}
DIMENSIONS = CONFIRMATION_DIMENSIONS | {
    "INDUSTRY_FUNDAMENTALS", "SUPPLY_DEMAND", "MAJOR_CATALYST",
    "COMMODITY_ANCHOR",
}
# Research and market data are production inputs. Offline validation archives are not.
MEMBER_LINE_PREFIX = "data/research/sector_member_daily.jsonl#L"
SOURCE = re.compile(
    r"^(?:https?://\S+|(?:data|research)(?:/(?!\.\.(?:/|$))[\w.-]+)+"
    # Only the rolling member file has an industry line locator. Line 1 is the header.
    rf"|{re.escape(MEMBER_LINE_PREFIX)}(?:[2-9]|[1-9][0-9]+))$"
)


def _valid_day(value):
    return isinstance(value, str) and DAY.fullmatch(value) is not None


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def valid_evidence_fields(value):
    """Shared production evidence shape. Each caller applies its own date scope."""
    return (
        isinstance(value, dict)
        and _valid_day(value.get("trade_date"))
        and value.get("direction") in ("SUPPORT", "COUNTER")
        and isinstance(value.get("dimension"), str) and value["dimension"] in DIMENSIONS
        and value.get("impact") in ("NORMAL", "STRUCTURAL", "CRITICAL")
        and isinstance(value.get("source"), str)
        and SOURCE.fullmatch(value["source"]) is not None
        and has_text(value.get("finding"))
    )


def _valid_evidence(value, trade_date):
    return (valid_evidence_fields(value) and value["trade_date"] == trade_date
            and value["direction"] == "SUPPORT")


def confirmation_evidence_errors(episode, code, day):
    """Check each fact once, keeping the original support test for frozen decisions."""
    decision_date = episode.get("d123_decision_trade_date")
    facts = episode.get("confirmation_evidence")
    supported = set()
    errors = []
    for fact in facts if isinstance(facts, list) else []:
        if not (valid_evidence_fields(fact) and fact["trade_date"] == decision_date
                and fact.get("industry_code") == code):
            if decision_date == day and not errors:
                errors.append(f"{code}:confirmation_evidence_invalid")
            continue
        if fact["direction"] == "SUPPORT" and (
                fact["dimension"] != "MARKET_STRUCTURE" or fact["impact"] in {"STRUCTURAL", "CRITICAL"}):
            supported.add(fact["dimension"])
    if not CONFIRMATION_DIMENSIONS <= supported:
        errors.append(f"{code}:{episode.get('episode_id') or 'unknown'}:industry_confirmation_evidence_incomplete")
    return errors


def _usable_session(row):
    if not isinstance(row, dict) or not _valid_day(row.get("trade_date")):
        return False
    n, up = row.get("return_sample_size"), row.get("advancing_count")
    if not (type(n) is int and n > 0 and type(up) is int and 0 <= up <= n):
        return False
    values = [row.get(k) for k in ("median_1d_pct", "market_median_1d_pct",
                                   "relative_1d_vs_market_median_pct", "advance_ratio")]
    if not all(type(v) in (int, float) and math.isfinite(v) for v in values):
        return False
    median, market, relative, ratio = values
    return abs(median - market - relative) <= .002 and abs(up / n - ratio) <= .0001


# Check explicit numbers in prose, even when the program supplied the quote.
VALUE = r"(?:为|是|[:：=])?([+-]?\d+(?:\.\d+)?)"
MEDIAN = r"(?<!核心)当日(?:涨幅中位数?|中位数?涨幅|中位数?|涨幅)?" + VALUE + "%"
RELATIVE = r"(?<!核心)相对(?:主板映射样本中位|市场(?:中位数?)?)" + VALUE + r"(?:%|个百分点|pct)"
BREADTH = r"(?<!核心)当日广度" + VALUE + "%"
ADVANCING = (r"(核心)?上涨(?:家数)?(?:为|[:：])?(\d+)/(\d+)", r"(核心)?(\d+)/(\d+)上涨")


# Use a leading date, never a price reference within prose. Bare DD日 is a
# calendar shorthand, unlike the 3日 and 5日 rolling measures.
QUOTE_DATE = re.compile(r"(?:(?:(\d{4})年)?(\d{1,2})月(\d{1,2})|(\d{2}))日")


def _daily_quotes(text, day):
    """Separate full-industry quotes from core and exclusion samples."""
    if not isinstance(text, str):
        return "", ""
    text = re.sub(r"[^\S\n]+", "", text).replace("核心股", "核心").replace("％", "%")
    text = re.sub(r"(\d{4})-(\d{2})-(\d{2})", r"\1年\2月\3日", text)
    today = tuple(map(int, day.split("-")))
    industry, core = [], []
    for sentence in re.split(r"[。；;\n]", text):
        session, target = today, industry
        for part in re.split("[，,]", sentence):
            stamp = QUOTE_DATE.match(part)
            if stamp:
                y, m, d, short = stamp.groups()
                session = (int(y or today[0]), int(m or today[1]), int(d or short))
                part, target = part[stamp.end():], industry
            elif re.match(r"昨日|前一日|前日|此前|(?:近|过去|连续|前)\d+日", part):
                session = None
            elif part.startswith(("今日", "今天")) or (session is None and part.startswith("当日")):
                session = today
            if session != today:
                continue
            if part.startswith(("核心：", "核心:")) or re.match(r"(?:今日|今天)?(?:若|如果)?剔除", part):
                target = core
            elif part.startswith(("行业", "全行业")):
                target = industry
            target.append(part)
    return "；".join(industry), "；".join(core)


def _advancing_counts(text, core_text=""):
    for source, subset in ((text, False), (core_text, True)):
        for pattern in ADVANCING:
            for label, up, size in re.findall(pattern, source):
                yield subset or bool(label), int(up), int(size)


def _quote_errors(text, today):
    """Check explicit daily quotes only. Multi-day breadth has a different denominator."""
    text, core_text = _daily_quotes(text, today["trade_date"])
    n, up = today["return_sample_size"], today["advancing_count"]
    errors = set()
    for label, pattern, expected, tolerance in (
        ("median", MEDIAN, today["median_1d_pct"], .001),
        ("relative", RELATIVE,
         today["relative_1d_vs_market_median_pct"], .001),
        ("breadth", BREADTH, 100 * up / n, .011),
    ):
        if any(abs(float(x) - expected) > tolerance for x in re.findall(pattern, text)):
            errors.add(label)
    for core, u, total in _advancing_counts(text, core_text):
        if core:
            if not (0 < total <= n and 0 <= u <= up and 0 <= total - u <= n - up):
                errors.add("core_advancing_count")
        elif (u, total) != (up, n):
            errors.add("advancing_count")
    for key, pattern in (("close_below_prior_day_low_count", r"(?:跌破|低于)前(?:一)?日低点"),
                         ("close_above_prior_day_high_count", r"(?:突破|高于)前(?:一)?日高点")):
        for core, count, total in re.findall(r"(核心)?" + pattern + r"(\d+)(?:/(\d+)|只)", text) + re.findall(
                r"(核心)?(\d+)/(\d+)" + pattern, text):
            if core:
                continue
            if int(count) != today[key] or (total and int(total) != today["prior_range_sample_size"]):
                errors.add(key)
    return errors


def confirmation_quote(code, today):
    """Freeze the industry sample separately from the researcher's interpretation."""
    return {"industry_code": code, "source": "data/research/sector_discovery_audit.json",
            **{key: today[key] for key in ("trade_date", "median_1d_pct",
                "relative_1d_vs_market_median_pct", "advancing_count", "return_sample_size")}}


def confirmation_market_errors(code, day, sector, evidence, statements, quote=None):
    """Only for fresh confirmations. An adverse print triggers review, never an exit."""
    structure = sector.get("daily_structure") if isinstance(sector, dict) else None
    series = structure.get("series") if isinstance(structure, dict) else None
    if not isinstance(series, list) or len(series) < 2 or not all(map(_usable_session, series[-2:])):
        return [f"{code}:confirmation_sessions_missing_or_invalid"]
    prev, today = series[-2:]
    if (today["trade_date"] != day or prev["trade_date"] >= day
            or today.get("previous_observed_session_date") != prev["trade_date"]):
        return [f"{code}:confirmation_session_date_mismatch"]
    size = today.get("prior_range_sample_size")
    counts = [today.get(k) for k in ("close_above_prior_day_high_count", "close_below_prior_day_low_count")]
    if (type(size) is not int or size <= 0 or not all(type(x) is int and x >= 0 for x in counts)
            or sum(counts) > size):
        return [f"{code}:confirmation_range_invalid"]
    mismatches = set()
    for text in statements:
        mismatches.update(_quote_errors(text, today))
    errors = [f"{code}:confirmation_quote_mismatch:{key}" for key in sorted(mismatches)]

    def has_breadth(text):
        return bool(re.search(BREADTH, text)) or any(not core for core, _, _ in _advancing_counts(text))

    supports = [e for e in evidence if e["direction"] == "SUPPORT"]
    if quote is not None:
        expected = confirmation_quote(code, today)
        if quote != expected or any(type(quote[k]) is not type(v) for k, v in expected.items()):
            errors.append(f"{code}:confirmation_quote_mismatch:industry_sample")
    else:
        # Older complete ledgers carry the sample only in their evidence text.
        quotes, _ = _daily_quotes("；".join(e["finding"] for e in supports), day)
        if not (re.search(MEDIAN, quotes) and re.search(RELATIVE, quotes) and has_breadth(quotes)):
            errors.append(f"{code}:confirmation_daily_quotes_required")
    relative = today["relative_1d_vs_market_median_pct"]
    weaker = (today["advancing_count"] * prev["return_sample_size"]
              < prev["advancing_count"] * today["return_sample_size"]
              and relative < prev["relative_1d_vs_market_median_pct"])
    if not weaker and relative >= 0:
        return errors

    # Reuse dated, sourced evidence. A different industry or a repeated decision
    # cannot resolve an adverse observation for this industry.
    dimension = "RELATIVE_STRENGTH" if relative < 0 else "MARKET_BREADTH"

    def has_metric(text):
        return re.search(RELATIVE, text) if relative < 0 else has_breadth(text)

    def has_counter_quote(fact):
        text, _ = _daily_quotes(fact["finding"], day)
        if has_metric(text):
            return True
        # A direct audit reference supplies the figures. Old dates and expressly
        # labelled subsets alone cannot stand in for today's industry counter.
        return (isinstance(quote, dict) and fact.get("source") == quote.get("source")
                and bool(text.strip("；")) and not has_metric(text.replace("核心", "")))

    counters = {e["finding"].strip() for e in evidence
                if e["direction"] == "COUNTER" and e["dimension"] == dimension
                and has_counter_quote(e)}
    if not counters.difference(e["finding"].strip() for e in supports):
        errors.append(f"{code}:confirmation_counter_required:{dimension}")
    if relative < 0 or today["median_1d_pct"] < 0:
        required = "RELATIVE_STRENGTH" if relative < 0 else "MARKET_STRUCTURE"
        other = {e["finding"].strip() for e in supports
                 if e["dimension"] != required or (e.get("window_trading_days") or 1) == 1}
        if not any(e["dimension"] == required and (e.get("window_trading_days") or 1) > 1
                   and e["finding"].strip() not in counters | other
                   and (required != "MARKET_STRUCTURE" or e["impact"] in {"STRUCTURAL", "CRITICAL"})
                   for e in supports):
            errors.append(f"{code}:continuity_review_required:{required}")
    return errors


def _history_errors(episode, code, day):
    errors = []
    history = episode.get("state_history")
    prefix = f"{code}:{episode.get('episode_id', 'unknown')}"
    if not isinstance(history, list) or not history:
        return [f"{prefix}:industry_history_missing"], [], {}
    sessions = []
    state_by_date = {}
    previous_state = None
    previous_date = None
    for index, event in enumerate(history):
        if (
            not isinstance(event, dict)
            or not _valid_day(event.get("trade_date"))
            or event.get("trade_date") > day
            or event.get("to") not in TRACK
        ):
            errors.append(f"{prefix}:industry_history_invalid")
            continue
        date = event["trade_date"]
        if index == 0:
            if event.get("from") is not None:
                errors.append(f"{prefix}:industry_history_initial_from_invalid")
            if date != episode.get("trigger_trade_date"):
                errors.append(f"{prefix}:industry_history_trigger_mismatch")
        else:
            if event.get("from") != previous_state:
                errors.append(f"{prefix}:industry_history_chain_broken")
            if previous_date is not None and date < previous_date:
                errors.append(f"{prefix}:industry_history_date_order_invalid")
            if date == previous_date and event.get("event") != "same_day_revision":
                errors.append(f"{prefix}:industry_history_duplicate_date")
        if date not in sessions:
            sessions.append(date)
        previous_state = event.get("to")
        previous_date = date
        state_by_date[date] = event.get("to")
    if history and isinstance(history[-1], dict):
        if history[-1].get("trade_date") != day:
            errors.append(f"{prefix}:industry_history_not_current")
    return errors, sessions, state_by_date


def _episode_errors(episode, code, day):
    errors = []
    if not isinstance(episode, dict):
        return [f"{code}:industry_episode_invalid"]
    trigger = episode.get("trigger_trade_date")
    episode_id = episode.get("episode_id")
    prefix = f"{code}:{episode_id or 'unknown'}"
    if not _valid_day(trigger) or trigger > day:
        errors.append(f"{prefix}:industry_trigger_date_invalid")
    if episode_id != f"{code}#{trigger}":
        errors.append(f"{prefix}:industry_episode_identity_invalid")
    if episode.get("initial_discovery_basis") not in DISCOVERY_BASES:
        errors.append(f"{prefix}:industry_discovery_basis_invalid")
    fact = episode.get("trigger_evidence")
    if not _valid_evidence(fact, trigger) or (trigger == day and fact.get("industry_code") != code):
        errors.append(f"{prefix}:industry_trigger_evidence_invalid")

    history_errors, sessions, state_by_date = _history_errors(
        episode, code, day
    )
    errors.extend(history_errors)
    stage = episode.get("d123_stage")
    decision = episode.get("d123_decision")
    decision_date = episode.get("d123_decision_trade_date")
    if (stage == "D1" and trigger == day and episode.get("initial_discovery_basis") == "ONE_DAY_SURGE"
            and state_by_date.get(day) != "观察"):
        errors.append(f"{prefix}:industry_surge_must_observe")
    if stage not in {"D1", "D2", "D3"}:
        errors.append(f"{prefix}:industry_d123_stage_invalid")
    if decision not in {"PENDING", "CONFIRMED", "NOT_CONFIRMED"}:
        errors.append(f"{prefix}:industry_d123_decision_invalid")
    if decision == "PENDING":
        if decision_date is not None:
            errors.append(f"{prefix}:industry_pending_has_decision_date")
        if stage == "D3":
            errors.append(f"{prefix}:industry_d3_pending_invalid")
        expected_sessions = {"D1": 1, "D2": 2}.get(stage)
        if expected_sessions is not None and len(sessions) != expected_sessions:
            errors.append(f"{prefix}:industry_pending_stage_session_mismatch")
    else:
        if not _valid_day(decision_date) or decision_date not in sessions:
            errors.append(f"{prefix}:industry_decision_date_invalid")
        required_index = {"D1": 0, "D2": 1, "D3": 2}.get(stage)
        if required_index is not None and (
            len(sessions) <= required_index or sessions[required_index] != decision_date
        ):
            errors.append(f"{prefix}:industry_decision_stage_date_mismatch")
        if stage in {"D1", "D2"} and decision != "CONFIRMED":
            errors.append(f"{prefix}:industry_early_negative_verdict_invalid")
        if stage == "D1" and (
            episode.get("initial_discovery_basis") == "ONE_DAY_SURGE"
            or state_by_date.get(decision_date) != "趋势确认"
        ):
            errors.append(f"{prefix}:industry_d1_confirmation_unsubstantiated")
        if stage == "D2" and state_by_date.get(decision_date) != "趋势确认":
            errors.append(f"{prefix}:industry_d2_confirmation_unsubstantiated")
        if stage == "D3":
            confirmed_on_decision = state_by_date.get(decision_date) == "趋势确认"
            if (decision == "CONFIRMED") != confirmed_on_decision:
                errors.append(f"{prefix}:industry_d3_verdict_state_mismatch")
        if stage == "D3" and len(sessions) < 3:
            errors.append(f"{prefix}:industry_d3_sessions_insufficient")
        # Confirmation requires independent industry evidence.
        if decision == "CONFIRMED":
            errors.extend(confirmation_evidence_errors(episode, code, day))

    if episode.get("backfill_audit") is not None or episode.get("d123_backfill_audit") is not None:
        errors.append(f"{prefix}:historical_backfill_not_allowed")
    if trigger == day and (len(sessions) != 1 or sessions[0] != day):
        errors.append(f"{prefix}:new_industry_episode_history_invalid")
    return errors



def industry_review_phase(row):
    """Single effective phase for report, tracking and independent routing."""
    life = row.get("industry_lifecycle") or {}
    episodes = life.get("episodes") or []
    if episodes:
        ep = episodes[-1]
        return ep.get("d123_stage"), ep.get("d123_decision"), ep.get("d123_decision_trade_date")
    return None, None, None


def industry_repair_dates(row):
    """Consecutive downgraded closes in this episode. Last revision wins per date."""
    _, decision, confirmed_on = industry_review_phase(row)
    if decision != "CONFIRMED" or not confirmed_on or row.get("market_state") not in ("候选趋势", "观察"):
        return []
    history = row["industry_lifecycle"]["episodes"][-1].get("state_history") or []
    daily = {e["trade_date"]: e["to"] for e in history if e.get("trade_date", "") > confirmed_on}
    dates = []
    for day, state in daily.items():
        if state == "趋势确认":
            dates.clear()
        else:
            dates.append(day)
    return dates


def industry_expiry_date(row):
    """The first verdict remains frozen even when the later repair window ends."""
    stage, decision, day = industry_review_phase(row)
    if stage == "D3" and decision == "NOT_CONFIRMED":
        return day
    dates = industry_repair_dates(row)
    return dates[REPAIR_LIMIT - 1] if len(dates) >= REPAIR_LIMIT else None


def industry_tracking_active(row):
    return (row.get("market_state") in TRACK
            and industry_review_phase(row)[1] in {"PENDING", "CONFIRMED"}
            and industry_expiry_date(row) is None)


def industry_route_lifecycle(row):
    """Return route provenance; validation of evidence and history is separate."""
    if not isinstance(row, dict):
        return None
    life = row.get("industry_lifecycle") or {}
    episodes = life.get("episodes") or []
    if len(episodes) == 1:
        latest = episodes[0]
        return {
            "industry_code": row.get("industry_code"),
            "episode_id": latest.get("episode_id"),
            "d123_stage": latest.get("d123_stage"),
            "d123_decision": latest.get("d123_decision"),
            "d123_decision_trade_date": latest.get("d123_decision_trade_date"),
        }
    return None


def industry_route_confirmed(row):
    route = industry_route_lifecycle(row)
    return bool(
        isinstance(row, dict)
        and row.get("market_state") == "趋势确认"
        and row.get("benefit_level") in {"CORE", "DIRECT"}
        and route is not None
        and route.get("d123_decision") == "CONFIRMED"
    )


def index_industries(registry, errors):
    """One market path per code. Benefit and industrial evidence belong to each link."""
    result = {}
    beneficiaries = set()
    for theme in registry["trends"]:
        rows = theme["industry_assessments"]
        codes = [r["industry_code"] for r in rows]
        if len(set(codes)) != len(rows):
            errors.append("duplicate_industry")
        if (not rows or codes != theme.get("industry_codes")
                or [r["industry_name"] for r in rows] != theme.get("industry_names")):
            errors.append(f"{theme['episode_id']}:sw3_route_or_identity_mismatch")
        for row in rows:
            code = row["industry_code"]
            if row["benefit_level"] not in {"CORE", "DIRECT", "RELATED", "UNVERIFIED"}:
                errors.append(f"{code}:invalid_benefit_level")
            if row["benefit_level"] in {"CORE", "DIRECT"}:
                beneficiaries.add(code)
            first = result.setdefault(code, row)
            if not re.fullmatch(r"S[0-9]{6}", code) or row["market_state"] not in TRACK:
                errors.append(f"{code}:invalid_industry")
            if any(row[k] != first[k] for k in ("industry_name", "market_state", "industry_lifecycle")):
                errors.append("cross_theme_industry_lifecycle_mismatch")
    for code, row in result.items():
        if row["market_state"] == "趋势确认" and code not in beneficiaries:
            errors.append(f"{code}:confirmed_without_direct_benefit")
    return result


def validate_industry_lifecycle(current, previous, day, *, same_day=False):
    """Validate an assessment's independent lifecycle against its prior record."""
    code = current.get("industry_code", "unknown")
    errors = []
    life = current.get("industry_lifecycle")
    if (not isinstance(life, dict) or set(life) != {"episodes"}
            or not isinstance(life.get("episodes"), list) or len(life["episodes"]) != 1):
        return [f"{code}:independent_industry_episode_required"]
    episodes = life["episodes"]
    if not all(isinstance(x, dict) for x in episodes):
        return [f"{code}:industry_episodes_invalid"]

    errors.extend(_episode_errors(episodes[0], code, day))
    latest = episodes[-1]
    history = latest.get("state_history") or []
    if not history or history[-1].get("to") != current.get("market_state"):
        errors.append(f"{code}:industry_current_state_history_mismatch")
    if current.get("market_state") == "趋势确认" and latest.get("d123_decision") != "CONFIRMED":
        errors.append(f"{code}:industry_confirmed_state_without_confirmed_lifecycle")

    old_life = (previous or {}).get("industry_lifecycle") or {}
    old_episodes = old_life.get("episodes")
    if previous is None:
        if latest.get("trigger_trade_date") != day or latest.get("d123_stage") != "D1":
            errors.append(f"{code}:new_industry_must_start_d1")
        return errors
    if (set(old_life) != {"episodes"} or not isinstance(old_episodes, list)
            or len(old_episodes) != 1):
        return errors + [f"{code}:previous_independent_episode_required"]

    prior = old_episodes[0]
    if (prior.get("d123_decision") == "CONFIRMED"
            and prior.get("d123_decision_trade_date") != day
            and any(prior.get(k) != latest.get(k) for k in ("confirmation_evidence", "confirmation_quote"))):
        errors.append(f"{code}:industry_confirmation_evidence_rewritten")

    if same_day:
        # A correction can change today's close, never reopen an earlier expiry.
        expired_on = industry_expiry_date(previous)
        if expired_on and expired_on < day and current.get("market_state") == "趋势确认":
            errors.append(f"{code}:industry_already_expired")
        old, new = old_episodes[-1], episodes[-1]
        immutable = (
            "episode_id", "trigger_trade_date", "initial_discovery_basis",
            "trigger_evidence", "backfill_audit",
        )
        if any(old.get(key) != new.get(key) for key in immutable):
            errors.append(f"{code}:same_day_industry_episode_identity_changed")
        if any(old.get(key) != new.get(key) for key in (
            "d123_stage", "d123_decision", "d123_decision_trade_date"
        )):
            errors.append(f"{code}:same_day_industry_d123_changed")
        old_history, new_history = old.get("state_history"), new.get("state_history")
        if not isinstance(old_history, list) or not isinstance(new_history, list) or (
            new_history[:len(old_history)] != old_history
        ):
            errors.append(f"{code}:same_day_industry_history_rewritten")
        elif current.get("market_state") == previous.get("market_state"):
            if new_history != old_history:
                errors.append(f"{code}:same_day_industry_unnecessary_history_event")
        elif (
            len(new_history) != len(old_history) + 1
            or new_history[-1].get("trade_date") != day
            or new_history[-1].get("event") != "same_day_revision"
            or new_history[-1].get("from") != previous.get("market_state")
            or new_history[-1].get("to") != current.get("market_state")
        ):
            errors.append(f"{code}:same_day_industry_revision_event_missing")
        return errors

    if not industry_tracking_active(previous):
        return errors + [f"{code}:expired_industry_must_not_be_in_previous_active_baseline"]
    old_last = old_episodes[0]
    new_last = episodes[-1]
    immutable = (
        "episode_id", "trigger_trade_date", "initial_discovery_basis",
        "trigger_evidence", "backfill_audit",
    )
    if any(old_last.get(key) != new_last.get(key) for key in immutable):
        errors.append(f"{code}:industry_episode_identity_rewritten")
    old_history, new_history = old_last.get("state_history"), new_last.get("state_history")
    if not isinstance(old_history, list) or not isinstance(new_history, list) or (
        new_history[:len(old_history)] != old_history
    ):
        errors.append(f"{code}:industry_history_rewritten")
    elif (
        len(new_history) != len(old_history) + 1
        or new_history[-1].get("trade_date") != day
        or new_history[-1].get("from") != previous.get("market_state")
        or new_history[-1].get("to") != current.get("market_state")
    ):
        errors.append(f"{code}:industry_daily_history_event_missing")

    old_decision = old_last.get("d123_decision")
    if old_decision in {"CONFIRMED", "NOT_CONFIRMED"}:
        for key in ("d123_stage", "d123_decision", "d123_decision_trade_date"):
            if old_last.get(key) != new_last.get(key):
                errors.append(f"{code}:industry_final_d123_rewritten")
    else:
        expected_stage = {"D1": "D2", "D2": "D3"}.get(old_last.get("d123_stage"))
        if new_last.get("d123_stage") != expected_stage:
            errors.append(f"{code}:industry_d123_progression_invalid")
        if new_last.get("d123_decision") in {"CONFIRMED", "NOT_CONFIRMED"} and (
            new_last.get("d123_decision_trade_date") != day
        ):
            errors.append(f"{code}:industry_new_verdict_date_invalid")
    return errors
