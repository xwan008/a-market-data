"""Private pre-publication check of an admitted formal snapshot. No writes or orders."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import re

import intraday_market_sources as market


def _session(t):
    hm = t.strftime("%H%M")
    if "0930" <= hm < "1130":
        return t.date(), "AM"
    if "1300" <= hm < "1500":
        return t.date(), "PM"


def _current(slot, now):
    if not _session(now) or _session(slot) != _session(now) or now < slot:
        return False
    latest = max((t for t in market.SLOTS if t <= now.strftime("%H:%M")), default=None)
    return slot.strftime("%H:%M") == latest


def _quotes(source, symbols):
    # Only the exchange-qualified codes go to the original provider.
    codes = ",".join(sorted(symbols))
    if source == "tencent":
        return market.get("https://qt.gtimg.cn/q=" + codes, "gb18030")
    return market.get("https://hq.sinajs.cn/list=" + codes, "gb18030",
                      "https://finance.sina.com.cn/")


def _compare(row, quote, received, plan):
    metrics = row["metrics"]
    base = metrics["turnover_alignment"]
    old = row["components"][base["quote_source"] + "_quote"]["data"]
    start = datetime.fromisoformat(base["quote_at"])
    end = datetime.fromisoformat(quote["quote_at"])
    seconds = (end - start).total_seconds()
    if (seconds <= 0 or _session(start) != _session(end) or _session(end) != _session(received)
            or market.classify(end, received) != "LIVE" or quote["suspension_marker"]
            or quote["prev_close"] != old["prev_close"]):
        raise ValueError("QUOTE_NOT_COMPARABLE")

    qq = quote["source"] == "tencent"
    volume = market.number(quote["volume_raw"]) * (100 if qq else 1)
    amount = market.number(quote["amount_raw"]) * (10000 if qq else 1)
    dv, da = volume - base["quote_volume_shares"], amount - base["quote_amount_cny"]
    low, high = quote["low"], quote["high"]
    # Both endpoints may be rounded to lots and 10,000 CNY on Tencent.
    tolerance = (10000 + high * 100) * 2 if qq else 4
    if (volume <= 0 or amount <= 0 or dv < 0 or da < 0 or not 0 < low <= quote["price"] <= high
            or not dv * low - tolerance <= da <= dv * high + tolerance
            or not volume * low - tolerance <= amount <= volume * high + tolerance):
        raise ValueError("TURNOVER_NOT_COMPARABLE")

    price, vwap = quote["price"], amount / volume
    pace = dv * 60 / seconds
    lots = (metrics.get("window_volume_lots") or {}).get("5")
    prior = lots * 100 / 5 if lots is not None else None
    result = dict(status="CHECKED", source=quote["source"], quote_at=quote["quote_at"],
                  base_at=base["quote_at"],
                  received_at=received.isoformat(), price=price, vwap=vwap,
                  delta_shares=dv, elapsed_seconds=seconds, shares_per_minute=pace,
                  previous_5m_shares_per_minute=prior)
    if plan.get("entry") is not None:
        bottom, top, cap = map(market.number, plan["entry"])
        result["in_entry"] = bottom <= price <= min(top, cap)

    # Rising volume on a decline below VWAP only requests a closer look.
    if plan.get("minutes"):
        result["minute_reason"] = "CONTINUOUS_CONDITION"
    elif prior is not None and price < old["price"] and price < vwap and pace > prior:
        result["minute_reason"] = "PRICE_VOLUME_DIVERGENCE"
    return result


def _minutes(symbol, result, count):
    end = datetime.fromisoformat(result["quote_at"])
    # Return only completed observations in the same session, never points after the quote.
    floor = "1300" if end.hour >= 13 else "0930"
    labels = [t for t in market.completed_minute_labels(end) if t >= floor]
    # Include one preceding point for volume differences.
    start = datetime.fromisoformat(result["base_at"]).strftime("%H%M")
    recent = sum(label > start for label in labels)
    size = max(count, recent)
    if not recent or len(labels) <= size:
        raise ValueError("INCOMPLETE_WINDOW")
    expected = labels[-size - 1:]
    series = market.minute(symbol)
    if series["quality"] != "LIVE" or series["trade_date"] != end.date().isoformat():
        raise ValueError("MINUTE_UNAVAILABLE")
    points = [p for p in series["points"] if p["time"] in expected]
    if [p["time"] for p in points] != expected:
        raise ValueError("MINUTE_GAP")
    return points


def _review_quotes(stocks, plans):
    groups, results = {}, {}
    for symbol, plan in plans.items():
        row = stocks.get(symbol) or {}
        base = (row.get("metrics") or {}).get("turnover_alignment") or {}
        source = base.get("quote_source")
        if (not isinstance(symbol, str) or not re.fullmatch(r"(sh|sz|bj)[0-9]{6}", symbol)
                or row.get("core_gate") != "CORE_VALID" or base.get("status") != "VERIFIED"
                or source not in ("tencent", "sina")):
            results[symbol] = {"status": "UNVERIFIED", "reason": "NO_VERIFIED_BASE"}
            continue
        count = plan.get("minutes", 0) if isinstance(plan, dict) else None
        if type(count) is not int or count < 0:
            results[symbol] = {"status": "UNVERIFIED", "reason": "INVALID_PLAN"}
            continue
        groups.setdefault(source, []).append(symbol)

    for source, symbols in groups.items():
        try:
            raw, received = _quotes(source, symbols)
        except (OSError, RuntimeError, ValueError):
            for symbol in symbols:
                results[symbol] = {"status": "UNVERIFIED", "reason": "QUOTE_FETCH_FAILED"}
            continue
        parse = market.parse_tencent if source == "tencent" else market.parse_sina
        for symbol in symbols:
            try:
                quote = parse(raw, symbol)
                results[symbol] = _compare(stocks[symbol], quote, received, plans[symbol])
            except (LookupError, TypeError, ValueError, ArithmeticError):
                results[symbol] = {"status": "UNVERIFIED", "reason": "QUOTE_NOT_COMPARABLE"}
    return results


def _supplement_minutes(results, plans):
    needed = [s for s, r in results.items() if r.get("minute_reason")]
    if not needed:
        return
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {s: pool.submit(_minutes, s, results[s], plans[s].get("minutes", 0))
                for s in needed}
        for symbol, job in jobs.items():
            try:
                results[symbol]["points"] = job.result()
            except (OSError, RuntimeError, ValueError, LookupError, TypeError,
                    ArithmeticError, AttributeError):
                results[symbol]["status"] = "MINUTE_UNVERIFIED"


def recheck(snapshot, plans):
    """Return evidence for the frozen plans. CHECKED never authorizes an action."""
    slot = datetime.fromisoformat(snapshot["slot"])
    if (snapshot.get("mode") != "FORMAL" or snapshot.get("status") == "FAILED"
            or not _current(slot, market.now())):
        raise ValueError("NO_CURRENT_FORMAL_ROUND")

    results = _review_quotes(snapshot["stocks"], plans)
    _supplement_minutes(results, plans)

    # A delayed minute request can age any symbol's quote or cross the next slot.
    checked = market.now()
    _expire_quotes(slot, results, checked)
    return {"run_id": snapshot["run_id"], "slot": snapshot["slot"],
            "checked_at": checked.isoformat(), "reviews": results}


def _expire_quotes(slot, results, at):
    current = _current(slot, at)
    for symbol, result in results.items():
        if "quote_at" not in result:
            continue
        if not current or market.classify(datetime.fromisoformat(result["quote_at"]), at) != "LIVE":
            results[symbol] = {"status": "UNVERIFIED", "reason": "QUOTE_EXPIRED",
                               "quote_at": result["quote_at"]}


def finalize(review, monitored):
    """Match the original monitoring roster locally, without fetching another quote."""
    results = {symbol: review["reviews"].get(symbol, {"status": "UNVERIFIED", "reason": "MISSING_REVIEW"})
               for symbol in monitored}
    at = market.now()
    _expire_quotes(datetime.fromisoformat(review["slot"]), results, at)
    return {**review, "pre_publish_at": at.isoformat(), "reviews": results}
