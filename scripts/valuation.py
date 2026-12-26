"""Valuation dates, bounded reuse and coverage shared by both market refreshes."""
from __future__ import annotations

from collections import Counter
from datetime import date, time
import math

RATIOS = ("pe_ttm", "pe_dynamic", "pb")
FIELDS = (*RATIOS, "market_cap")
MIN_COVERAGE = .95


def previous_session(day: str) -> str:
    # Use the same exchange calendar as trend_buy_revision, never weekdays.
    import akshare as ak
    sessions = sorted({date.fromisoformat(str(x)[:10]) for x in ak.tool_trade_date_hist_sina()["trade_date"]})
    i = sessions.index(date.fromisoformat(day))
    if not i or (sessions[i] - sessions[i - 1]).days > 14:
        raise ValueError("previous session not verified")
    return sessions[i - 1].isoformat()


def in_window(stamp, day, previous):
    """The previous session is frozen once at collection, never inferred from the last run."""
    if not isinstance(day, str) or not isinstance(stamp, str):
        return False
    try:
        if date.fromisoformat(stamp).isoformat() != stamp:
            return False
    except ValueError:
        return False
    return stamp == day or (stamp == previous and stamp < day)


def usable(row):
    # The admission filter separately requires a positive ratio. A cap alone never suffices.
    return any(type(row.get(k)) in (int, float) and math.isfinite(row[k]) for k in RATIOS)


def _nonzero(value):
    return type(value) in (int, float) and math.isfinite(value) and value != 0


def annualized_pe(cap, financials, day):
    """Both inputs are in CNY. Use disclosed cumulative parent profit, including losses."""
    profit = financials.get("net_profit")
    if not (_nonzero(cap) and cap > 0 and _nonzero(profit)):
        return None
    try:
        cutoff = date.fromisoformat(day)
        report = date.fromisoformat(financials.get("report_date"))
        notice = date.fromisoformat(financials.get("notice_date"))
        if not report <= notice <= cutoff:
            return None
        for key in ("financial_update_date", "core_profit_update_date"):
            updated = financials.get(key)
            if updated and date.fromisoformat(updated) > cutoff:
                return None
    except (TypeError, ValueError):
        return None
    quarter = {(3, 31): 1, (6, 30): 2, (9, 30): 3, (12, 31): 4}.get((report.month, report.day))
    if not quarter:
        return None
    result = round(cap * quarter / (4 * profit), 2)
    return result if _nonzero(result) else None


def _tencent_pe(quote, day):
    if not (_nonzero(quote.get("pe_dynamic")) and _nonzero(quote.get("price")) and quote["price"] > 0):
        return None
    try:
        if date.fromisoformat(str(quote.get("date"))).isoformat() != day:
            return None
        if time.fromisoformat(str(quote.get("time"))) < time(15):
            return None
    except (ValueError, TypeError):
        return None
    return quote["pe_dynamic"]


def _current_values(snapshot, quote, financials, day):
    # A fallback may supply the dynamic PE only. Keep other same-date fields unchanged.
    values = dict(snapshot) if day and snapshot.get("valuation_date") == day else {}
    if _nonzero(values.get("pe_dynamic")):
        return values, "eastmoney_f9"
    pe = _tencent_pe(quote, day)
    source = "tencent_dynamic"
    if pe is None:
        pe = annualized_pe(values.get("market_cap"), financials, day)
        source = "calculated_annualized_parent_profit"
    values["pe_dynamic"] = pe
    if pe is None:
        return values, None
    values["valuation_date"] = day
    values.setdefault("source", source)
    return values, source


def apply_snapshot(rows, stocks, snapshot, day, errors, *, tencent=None):
    """Replace an entire valuation at a time. Never stamp yesterday's PE with today's PB."""
    fresh = reused = expired = 0
    tencent = tencent or {}
    pe_sources = Counter()
    pe_disagreements = 0
    fresh_fields = dict.fromkeys(FIELDS, 0)
    prior = None
    checked = False
    for code, row in rows.items():
        new, pe_source = _current_values(snapshot.get(code) or {}, tencent.get(code) or {}, row, day)
        old = (stocks.get(code) or {}).get("fundamentals") or {}
        warnings = [w for w in row.get("warnings", []) if not w.startswith("valuation_")]
        source = None
        values = {}
        if day and new.get("valuation_date") == day and usable(new):
            fresh += 1
            values = new
            source = new["source"]
            if pe_source == "tencent_dynamic":
                derived = annualized_pe(new.get("market_cap"), row, day)
                if derived is not None and not math.isclose(
                        new["pe_dynamic"], derived, rel_tol=.005, abs_tol=.02):
                    warnings.append("valuation_pe_dynamic_disagreement")
                    pe_disagreements += 1
            for key in FIELDS:
                fresh_fields[key] += int(new.get(key) is not None)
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
                pe_source = "previous_verified_snapshot" if _nonzero(old.get("pe_dynamic")) else None
                warnings.append("valuation_stale_fallback")
            else:
                expired += 1
                warnings.append("valuation_out_of_window")
        if not values:
            warnings.append("valuation_unavailable")
        for key in ("valuation_date", *FIELDS):
            row[key] = values.get(key)
        pe_sources[pe_source or "unavailable"] += 1
        row["sources"] = {**(row.get("sources") or {}), "valuation": source, "pe_dynamic": pe_source}
        row["warnings"] = sorted(set(warnings))
    return {
        "valuation_usable": fresh + reused,
        "valuation_fresh_coverage": round(fresh / len(rows), 6) if rows else 0,
        "valuation_fallback_coverage": round(reused / len(rows), 6) if rows else 0,
        "valuation_fresh_by_field": fresh_fields,
        "pe_dynamic_sources": dict(pe_sources),
        "pe_dynamic_disagreements": pe_disagreements,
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
    by_field = stats.get("valuation_fresh_by_field", {})
    fields = " ".join(f"{k}={n}/{total}" for k, n in by_field.items())
    message = (f"fresh={fresh}/{total} fallback={reused} "
               f"out_of_window={stats.get('valuation_out_of_window', 0)} "
               f"usable={usable_count}/{total} source_errors={len(errors)} {fields}")
    print("VALUATION_COVERAGE", message)
    print("DYNAMIC_PE_SOURCES", stats.get("pe_dynamic_sources", {}),
          "disagreements", stats.get("pe_dynamic_disagreements", 0))
    if not total or usable_count != fresh + reused or usable_count / total < MIN_COVERAGE:
        raise SystemExit("VALUATION_COVERAGE_FAILED " + message)
    if errors or reused or not fresh_enough(stats, total) or any(
            n / total < MIN_COVERAGE for n in by_field.values()):
        print("::warning title=Valuation refresh degraded::" + message)
