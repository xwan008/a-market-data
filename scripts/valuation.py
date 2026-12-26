"""Valuation dates, bounded reuse and coverage shared by both market refreshes."""
from __future__ import annotations

from datetime import date
import math

RATIOS = ("pe_ttm", "pe_dynamic", "pb")
FIELDS = (*RATIOS, "market_cap")
MIN_COVERAGE = .95


def previous_session(day: str) -> str:
    # Use the same exchange calendar as trend_buy_revision, never weekdays.
    import akshare as ak
    sessions = sorted({str(x)[:10] for x in ak.tool_trade_date_hist_sina()["trade_date"]})
    i = sessions.index(day)
    if not i or (date.fromisoformat(day) - date.fromisoformat(sessions[i - 1])).days > 14:
        raise ValueError("previous session not verified")
    return sessions[i - 1]


def in_window(stamp, day, previous):
    """The previous session is frozen once at collection, never inferred from the last run."""
    return bool(day and stamp and (stamp == day or
                (isinstance(previous, str) and previous < day and stamp == previous)))


def usable(row):
    # The admission filter separately requires a positive ratio. A cap alone never suffices.
    return any(type(row.get(k)) in (int, float) and math.isfinite(row[k]) for k in RATIOS)


def apply_snapshot(rows, stocks, snapshot, day, errors):
    """Replace an entire valuation at a time. Never stamp yesterday's PE with today's PB."""
    fresh = reused = expired = 0
    prior = None
    checked = False
    for code, row in rows.items():
        new = snapshot.get(code) or {}
        old = (stocks.get(code) or {}).get("fundamentals") or {}
        warnings = [w for w in row.get("warnings", []) if not w.startswith("valuation_")]
        source = None
        values = {}
        if day and new.get("valuation_date") == day and usable(new):
            fresh += 1
            values = new
            source = new["source"]
        elif usable(old):
            stamp = old.get("valuation_date")
            if day and isinstance(stamp, str) and stamp < day and not checked:
                checked = True
                try:
                    prior = previous_session(day)
                except Exception as exc:
                    # Calendar outage must never authorize an older valuation.
                    errors.append("eastmoney_valuation:calendar:" + type(exc).__name__)
            if in_window(stamp, day, prior):
                reused += 1
                values = old
                source = "previous_verified_snapshot"
                warnings.append("valuation_stale_fallback")
            else:
                expired += 1
                warnings.append("valuation_out_of_window")
        if not values:
            warnings.append("valuation_unavailable")
        for key in ("valuation_date", *FIELDS):
            row[key] = values.get(key)
        row["sources"] = {**(row.get("sources") or {}), "valuation": source}
        row["warnings"] = sorted(set(warnings))
    return {
        "valuation_usable": fresh + reused,
        "valuation_fresh_usable": fresh,
        "valuation_stale_fallback": reused,
        "valuation_out_of_window": expired,
        "valuation_previous_trade_date": prior,
        **{key + "_usable": sum(r.get(key) is not None for r in rows.values()) for key in RATIOS},
    }


def fresh_enough(stats, total):
    return bool(total and (stats.get("valuation_fresh_usable") or 0) / total >= MIN_COVERAGE)


def check_coverage(stats, total):
    """Make degradation visible even if a bounded fallback permits publication."""
    fresh = stats.get("valuation_fresh_usable", 0)
    reused = stats.get("valuation_stale_fallback", 0)
    usable_count = stats.get("valuation_usable", 0)
    errors = [e for e in stats.get("errors", []) if str(e).startswith("eastmoney_valuation:")]
    message = (f"fresh={fresh}/{total} fallback={reused} "
               f"out_of_window={stats.get('valuation_out_of_window', 0)} "
               f"usable={usable_count}/{total} source_errors={len(errors)}")
    print("VALUATION_COVERAGE", message)
    if not total or usable_count != fresh + reused or usable_count / total < MIN_COVERAGE:
        raise SystemExit("VALUATION_COVERAGE_FAILED " + message)
    if errors or reused or not fresh_enough(stats, total):
        print("::warning title=Valuation refresh degraded::" + message)
