"""Research-only, two direct market reads around a caller's private assessment."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass
import datetime as dt
import json
import math
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
import intraday_focus_collector as collector
import intraday_market_sources as market

DEFAULT_ARCHIVE = Path.home() / ".local/state/intraday-live"


def session(now):
    # Check the calendar separately. Do not carry a morning assessment across lunch.
    hm = now.strftime("%H%M")
    if now.weekday() < 5:
        if "0930" <= hm < "1130":
            return now.date(), "AM"
        if "1300" <= hm < "1500":
            return now.date(), "PM"
    return None


def stamp(value):
    t = dt.datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("MISSING_TIMEZONE")
    return t.astimezone(market.TZ)


def fresh(q, at):
    if q.get("quality") != "LIVE":
        return False
    try:
        t, received = stamp(q["quote_at"]), stamp(q["received_at"])
        return (session(t) == session(at) and session(at) is not None
                and t <= received <= at and (at - t).total_seconds() <= 60)
    except (KeyError, TypeError, ValueError):
        return False


def scope_for(codes, expected):
    if codes:
        symbols = sorted({collector.symbol(code) for code in codes})
        return ({"status": "ok", "data": {"symbols": symbols, "scope_status": "SAMPLE"}},
                {"status": "skipped"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        baseline = pool.submit(collector.wrapped, lambda: collector.baseline(expected))
        holdings = pool.submit(collector.wrapped, collector.holdings)
        return baseline.result(), holdings.result()


def observe(frame, sym, at):
    """Keep provenance beside each comparison. Missing evidence never means zero."""
    row = frame["stocks"][sym]
    if row["core_gate"] != "CORE_VALID":
        return {"blocked": row["core_gate"]}
    cs = row["components"]
    q = next((collector.data(cs, k) for k in ("tencent_quote", "sina_quote")
              if collector.data(cs, k).get("quality") == "LIVE"), {})
    if q.get("symbol") != sym or not fresh(q, at):
        return {"blocked": "QUOTE_INVALID_OR_STALE"}
    minute = collector.data(cs, "minute")
    mt = stamp(minute["last_minute_at"])
    if (not collector.complete_minute(minute) or session(mt) != session(at)
            or not 0 <= (at - mt).total_seconds() <= 120):
        return {"blocked": "MINUTE_INVALID_OR_STALE"}
    result = {"quote": q, "minute_at": mt.isoformat(), "signals": {}}

    def add(key, value, source, when):
        if type(value) in (int, float) and math.isfinite(value):
            result["signals"][key] = {"value": value, "source": source, "at": when}

    add("price", q["price"], q["source"], q["quote_at"])
    metrics = row["metrics"]
    if metrics["volume_units_crosschecked"]:
        when = minute["last_minute_at"]
        if metrics.get("vwap_candidate"):
            add("price_minus_vwap", q["price"] - metrics["vwap_candidate"], minute["source"], when)
        add("volume_ratio", metrics.get("same_time_volume_ratio"), minute["source"], when)
    board = frame["related_boards"].get(sym, {}).get("data") or {}
    if fresh(board, at):
        pct = board["change_pct_candidate"]
        add("board_pct", pct, board["board_code"], board["quote_at"])
        add("relative_pct", q["change_pct"] - pct, board["board_code"], board["quote_at"])
    for code, index in frame["market_indexes"].items():
        iq = index.get("data") or {}
        if iq.get("symbol") == code and fresh(iq, at):
            add(code, iq["change_pct"], iq["source"], iq["quote_at"])
    if collector.usable_fund_context(row):
        for n, window in row["fund_flow_evidence"]["windows"].items():
            end = stamp(window["end"])
            # Tencent deliberately excludes the last minute from its stable window.
            if session(end) == session(at) and 0 <= (at - end).total_seconds() <= 180:
                add("flow" + n, window["net_cny_candidate"]["main_net"],
                    collector.data(cs, "fund_flow")["source"], window["end"])
    return result


def observations(frame, at):
    out = {}
    for sym in frame["stocks"]:
        try:
            out[sym] = observe(frame, sym, at)
        except (KeyError, TypeError, ValueError, OverflowError):
            out[sym] = {"blocked": "INVALID_EVIDENCE"}
    return out


@dataclass(frozen=True)
class Entry:
    low: float
    high: float
    max_price: float

    def classify(self, price):
        if price < self.low:
            return "BELOW_RANGE"
        if price > self.max_price:
            return "ABOVE_CAP"
        if price > self.high:
            return "ABOVE_RANGE"
        return "IN_RANGE"


def freeze_checks(first, submitted):
    """Bind a private copy to this round before any second fetch."""
    checks = deepcopy(submitted)
    entries = {}
    for sym, item in checks.items():
        if not isinstance(item, dict) or "entry" not in item:
            continue
        raw = item.pop("entry")
        if "blocked" in first[sym]:
            continue
        if (not isinstance(raw, dict) or set(raw) != {"low", "high", "max_price"}
                or not all(type(v) in (int, float) and 0 < v < math.inf for v in raw.values())
                or raw["low"] > min(raw["high"], raw["max_price"])):
            entries[sym] = None
            continue
        entry = entries[sym] = Entry(**raw)
        # Additional triggers can demand review but cannot override the entry.
        bounds = item.setdefault("price", [])
        if isinstance(bounds, list):
            bounds.extend([entry.low, entry.high, entry.max_price])
    return checks, entries


def compare(before, after, checks, points):
    """Check only the thresholds actually relied upon. Never issue trade actions."""
    if "blocked" in before:
        return "BLOCKED_ORIGINAL", [before["blocked"]]
    if "blocked" in after:
        return "UNVERIFIED", [after["blocked"]]
    first, last = before["quote"], after["quote"]
    if stamp(last["quote_at"]) <= stamp(first["quote_at"]):
        return "UNVERIFIED", ["QUOTE_NOT_ADVANCED"]
    if first["source"] != last["source"]:
        return "UNVERIFIED", ["QUOTE_SOURCE_CHANGED"]
    if abs(first["prev_close"] - last["prev_close"]) > .005:
        return "UNVERIFIED", ["REFERENCE_PRICE_CHANGED"]
    if stamp(after["minute_at"]) < stamp(before["minute_at"]):
        return "UNVERIFIED", ["MINUTE_REGRESSION"]
    if not isinstance(checks, dict) or not checks:
        return "UNVERIFIED", ["NO_CHECKS"]
    missing, changed = [], []
    for key, bounds in checks.items():
        a, b = before["signals"].get(key), after["signals"].get(key)
        if not a or not b or a["source"] != b["source"] or stamp(b["at"]) <= stamp(a["at"]):
            missing.append(key)
            continue
        if not isinstance(bounds, list) or not bounds or not all(
            type(x) in (int, float) and math.isfinite(x) for x in bounds
        ):
            missing.append(key)
            continue
        values = [b["value"]]
        if key == "price":
            # A crossing and recovery must not disappear in an endpoint-only comparison.
            start = stamp(first["quote_at"]).strftime("%H%M")
            end = stamp(last["quote_at"]).strftime("%H%M")
            values.extend(pt["price"] for pt in points if start < pt["time"] <= end)
        for x in bounds:
            side = (a["value"] > x) - (a["value"] < x)
            if any(((v > x) - (v < x)) != side for v in values):
                changed.append(key)
                break
    if missing:
        return "UNVERIFIED", ["unverified:" + k for k in missing] + ["changed:" + k for k in changed]
    return ("REASSESS", changed) if changed else ("CHECKS_STABLE", [])


def review_board_breadth(current, previous, at):
    """Annotate auxiliary evidence only. No rank fields enter threshold checks."""
    for code, item in current["boards"].items():
        index_time = stamp(item["index_quote_at"])
        received = stamp(current["received_at"])
        item["index_age_seconds"] = round((at - index_time).total_seconds(), 3)
        if (session(index_time) != session(at) or session(received) != session(at)
                or not 0 <= item["index_age_seconds"] <= 60 or not 0 <= (at - received).total_seconds() <= 60):
            item["timing"] = "STALE_REFERENCE"
        else:
            item["timing"] = "INDEX_MATCH_ONLY" if item["index_match"] else "UNCONFIRMED"
        if previous is None:
            continue
        item["comparable"] = False
        prior = previous["boards"].get(code)
        if not prior or prior["total"] != item["total"] or prior["name"] != item["name"]:
            item["refresh"] = "NOT_COMPARABLE"
            continue
        item["count_changed"] = item["up"] != prior["up"]
        item["index_advanced"] = index_time > stamp(prior["index_quote_at"])
        if item["rank_volume"] < prior["rank_volume"]:
            item["refresh"] = "VOLUME_REGRESSED"
        elif item["rank_volume"] == prior["rank_volume"]:
            item["refresh"] = "NO_VOLUME_ADVANCE"
        else:
            item["refresh"] = "VOLUME_ADVANCED"
            item["comparable"] = (item["index_advanced"] and item["timing"] != "STALE_REFERENCE"
                                  and prior["timing"] != "STALE_REFERENCE")


def project(frame):
    """Keep price paths and verified fund windows. Raw series stay in memory for replay."""
    view = deepcopy(frame)
    for row in view["stocks"].values():
        cs = row["components"]
        # The collector already computed comparable sample counts, ratios and evidence.
        for name, field in (("same_time_history", "sessions"), ("fund_flow", "points")):
            data = collector.data(cs, name)
            if field in data:
                data[field + "_omitted_count"] = len(data.pop(field))
        for name, field in (("minute", "points"), ("daily", "bars")):
            data = collector.data(cs, name)
            items = data.get(field)
            if items:
                columns = list(items[0])
                data[field] = {"columns": columns, "rows": [[x[k] for k in columns] for x in items]}
    return view


def save(record, directory):
    directory = Path(directory).expanduser().resolve()
    if directory == ROOT or ROOT in directory.parents:
        raise ValueError("PRIVATE_ARCHIVE_OUTSIDE_REPOSITORY_REQUIRED")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (record["round_id"] + ".json")
    payload = json.dumps(record, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        f.write(payload)


def run(assess, codes=(), archive=DEFAULT_ARCHIVE, *, planned_slot=None):
    """The only live inputs are fresh gather calls. The archive is write-only."""
    start = market.now()
    period = session(start)
    if not period:
        raise ValueError("OUTSIDE_MARKET_SESSION")
    expected = collector.previous_session(start.date())
    slot = planned_slot or start.replace(second=0, microsecond=0)
    if slot.tzinfo is None or session(slot.astimezone(market.TZ)) != period or slot > start:
        raise ValueError("SLOT_MISMATCH")
    scope = scope_for(codes, expected)
    if not any(source.get("data", {}).get("symbols") for source in scope):
        baseline, positions = scope
        complete = baseline["status"] == "ok" and positions.get("data", {}).get("complete")
        return {"status": "NO_TARGETS" if complete else "NO_CONFIRMED_TARGETS",
                "baseline": baseline, "holdings_status": positions["status"],
                "holdings_error": positions.get("error")}
    round_id = uuid.uuid4().hex
    record = {"mode": "RESEARCH_ONLY", "round_id": round_id, "expected_baseline_date": expected}
    output = {"round_id": round_id, "mode": "RESEARCH_ONLY"}

    def capture(phase):
        now = market.now()
        if session(now) != period:
            raise ValueError("SESSION_CHANGED")
        frame = collector.gather(now, slot, expected, scope=scope, with_history=(phase == "before"))
        record[phase] = frame
        output[phase + "_timing"] = {k: frame[k] for k in ("started_at", "finished_at")}
        at = market.now()
        if session(at) != period:
            raise ValueError("SESSION_CHANGED")
        prior = record["before"]["board_breadth"] if phase == "after" else None
        review_board_breadth(frame["board_breadth"], prior, at)
        return observations(frame, at)

    try:
        first = capture("before")
        output["baseline_status"] = record["before"]["baseline"]["status"]
        if scope[0].get("error"):
            output["baseline_error"] = scope[0]["error"]
        if scope[1].get("error"):
            output["holdings_error"] = scope[1]["error"]
        output["holdings_source_status"] = record["before"]["holdings_source_status"]
        if not any("quote" in item for item in first.values()):
            return {**output, "status": "BLOCKED_ORIGINAL", "observations": first,
                    "board_breadth": record["before"]["board_breadth"]}
        # Do not let the caller mutate the evidence used to check its draft.
        request = {**deepcopy(output), "phase": "before", "observations": deepcopy(first),
                   "confirmed_holdings": list(scope[1].get("data", {}).get("symbols", [])),
                   "evidence": project(record["before"])}
        draft = assess(request)
        if not isinstance(draft, dict) or draft.get("round_id") != round_id or not isinstance(draft.get("checks"), dict):
            raise ValueError("UNMATCHED_DRAFT")
        if set(draft["checks"]) - first.keys():
            raise ValueError("UNEXPECTED_SYMBOL")
        checks, entries = freeze_checks(first, draft["checks"])
        record["assessment_finished_at"] = market.now().isoformat()
        output["frozen_at"] = record["assessment_finished_at"]
        last = capture("after")
        reviews = {}
        for sym, original in first.items():
            current = last.get(sym, {"blocked": "TARGET_MISSING"})
            cs = record["after"]["stocks"].get(sym, {}).get("components", {})
            points = collector.data(cs, "minute").get("points", [])
            status, reasons = compare(original, current, checks.get(sym), points)
            if sym in entries and entries[sym] is None:
                status, reasons = "UNVERIFIED", ["INVALID_ENTRY", *reasons]
            review = reviews[sym] = {"status": status, "reasons": reasons, "latest": current}
            entry = entries.get(sym)
            if entry is not None:
                review["frozen_entry"] = asdict(entry)
                review["entry_price_status"] = (
                    entry.classify(current["quote"]["price"])
                    if status in ("CHECKS_STABLE", "REASSESS") else "UNVERIFIED"
                )
            else:
                review["entry_price_status"] = "NO_PLAN"
            if status == "REASSESS" or any(k.startswith("changed:") for k in reasons):
                updated = record["after"]["stocks"][sym]
                reviews[sym]["updated_evidence"] = project({"stocks": {sym: updated}})["stocks"][sym]
        output.update(phase="after", reviews=reviews, checked_at=market.now().isoformat(),
                      market_indexes=record["after"]["market_indexes"],
                      market_breadth=record["after"]["market_breadth"],
                      market_activity_candidate=record["after"]["market_activity_candidate"],
                      board_breadth=record["after"]["board_breadth"],
                      related_boards=record["after"]["related_boards"])
        return output
    finally:
        # Never save the analyst's checks, text, positions, or proposed actions.
        if "before" in record:
            try:
                save(record, archive)
            except (OSError, ValueError, TypeError):
                print("ARCHIVE_FAILED", file=sys.stderr)


def exchange(request):
    print(json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":")), flush=True)
    return json.loads(sys.stdin.readline())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sample", nargs="+", help="Explicit six-digit stock codes, no account lookup")
    group.add_argument("--roster", action="store_true", help="Use validated TOP1 and confirmed positions")
    parser.add_argument("--slot", type=dt.time.fromisoformat, help="Planned Beijing time (HH:MM)")
    args = parser.parse_args()
    try:
        slot = dt.datetime.combine(market.now().date(), args.slot, market.TZ) if args.slot else None
        result = run(exchange, args.sample or (), planned_slot=slot)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    except Exception as exc:
        safe = {"SLOT_MISMATCH", "EXCHANGE_CALENDAR_DATE_UNVERIFIED", "PREVIOUS_SESSION_UNVERIFIED",
                "OUTSIDE_MARKET_SESSION", "SESSION_CHANGED", "UNMATCHED_DRAFT", "UNEXPECTED_SYMBOL",
                "NO_CONFIRMED_TARGETS", "EXCHANGE_CALENDAR_UNAVAILABLE", "REFERENCE_SESSION_NOT_IN_CALENDAR"}
        print(json.dumps({"status": "STOP", "reason": str(exc) if str(exc) in safe else type(exc).__name__}))
        sys.exit(1)
