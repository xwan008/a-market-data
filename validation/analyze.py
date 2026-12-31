"""Independent, forward-only sector trend lifecycle observations.

Never changes research/, data/, or any original algorithm.  Metrics are
signal-close -> future-close *observations*, not executable trades.
Missing days and unusable quote coverage are never interpreted as failures.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "validation"
HORIZONS = (1, 3, 5, 10, 20)
MIN_BASKET_COVERAGE = .9
def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def archive_days(base=BASE) -> list[tuple[str, Path]]:
    result = []
    for folder in sorted((base / "archive").glob("????-??-??")):
        if all((folder / n).is_file() for n in
               ("manifest.json", "trend_registry.json", "universe.json")):
            result.append((folder.name, folder))
    return result


def collect_prices(base=BASE, root=ROOT, asof=None) -> str:
    """Capture completed-day closes before 65-bar rolling history can expire."""
    latest = load(root / "data" / "latest.json")
    day = asof or datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    if latest.get("trade_date") != day or latest.get("market_status") in {
            "morning_session", "morning_closed", "afternoon_session"}:
        print("VALIDATION_PRICES_WAIT_FOR_COMPLETED_DAY", day)
        return "waiting"
    target = base / "prices" / (day + ".json")
    if target.exists():
        print("VALIDATION_PRICES_ALREADY_SAVED_IMMUTABLE", day)
        return "existing"

    track = set()
    window_start = (date.fromisoformat(day) - timedelta(days=80)).isoformat()
    for d, folder in archive_days(base):
        if window_start <= d <= day:
            universe = load(folder / "universe.json")
            for theme in universe.values():
                track.update(theme.get("constituents") or [])
    prices, daily_returns, calendar_count = {}, [], Counter()
    all_count, fresh_count = 0, 0
    for file in sorted((root / "data" / "history_shards").glob("*.json")):
        source = load(file)
        for code, company in (source.get("stocks") or {}).items():
            rows = sorted((r for r in company.get("history", [])
                           if isinstance(r.get("date"), str)), key=lambda r: r["date"])
            if not rows:
                continue
            all_count += 1
            for row in rows[-35:]:
                if row["date"] <= day and isinstance(row.get("close"), (int, float)) and row["close"] > 0:
                    calendar_count[row["date"]] += 1
            current = rows[-1]
            if current["date"] != day:
                continue
            close = current.get("close")
            if not isinstance(close, (int, float)) or close <= 0:
                continue
            fresh_count += 1
            if len(rows) > 1:
                previous = rows[-2].get("close")
                if isinstance(previous, (int, float)) and previous > 0:
                    change = (close / previous - 1) * 100
                    if -25 < change < 25:
                        daily_returns.append(change)
            if code in track:
                prices[code] = {
                    "close": round(close, 5),
                    "history_basis": company.get("history_basis"),
                }

    if not all_count or fresh_count / all_count < .8 or len(daily_returns) < 500:
        print("VALIDATION_PRICES_INCOMPLETE", day, fresh_count, all_count)
        return "incomplete"
    threshold = max(100, int(max(calendar_count.values()) * .4))
    calendar = sorted(d for d, n in calendar_count.items()
                      if n >= threshold and d <= day)
    if day not in calendar:
        raise ValueError("LATEST_DAY_NOT_IN_VERIFIED_CALENDAR")
    write(target, {
        "schema_version": 1, "trade_date": day, "price_source": "rolling_history_shards",
        "price_basis": "as_stored_in_history_shards",
        "research_and_portfolio_independent": True,
        "market_proxy": "equal_weight_daily_return_of_fresh_mainboard_stocks",
        "market_daily_return_pct": round(mean(daily_returns), 6),
        "market_daily_sample": len(daily_returns),
        "fresh_stock_coverage": round(fresh_count / all_count, 5),
        "expected_market_calendar": calendar,
        "tracked_stock_count": len(track),
        "stocks": prices
    })
    print("VALIDATION_PRICES_CAPTURED", day, len(prices), len(track))
    return "created"


def future_result(code, start, horizon, prices, calendar, end_day):
    if start not in calendar:
        return {"state": "data_gap", "reason": "signal_date_not_in_calendar"}
    at = calendar.index(start) + horizon
    if at >= len(calendar) or calendar[at] > end_day:
        return {"state": "pending"}
    target = calendar[at]
    required = calendar[calendar.index(start):at + 1]
    if any(d not in prices for d in required):
        return {"state": "data_gap", "reason": "missing_daily_snapshot", "target_date": target}
    before = prices[start].get("stocks", {}).get(code)
    after = prices[target].get("stocks", {}).get(code)
    if not before or not after or before.get("history_basis") != after.get("history_basis"):
        return {"state": "data_gap", "reason": "missing_or_mixed_price_basis", "target_date": target}
    base, last = before.get("close"), after.get("close")
    if not base or not last:
        return {"state": "data_gap", "reason": "invalid_prices", "target_date": target}
    compounded = 1.0
    for d in required[1:]:
        daily = prices[d].get("market_daily_return_pct")
        if not isinstance(daily, (int, float)):
            return {"state": "data_gap", "reason": "missing_market_benchmark", "target_date": target}
        compounded *= (1 + daily / 100)
    raw = (last / base - 1) * 100
    market = (compounded - 1) * 100
    return {
        "state": "matured", "target_date": target, "return_pct": round(raw, 3),
        "market_return_pct": round(market, 3),
        "excess_vs_market_pct": round(raw - market, 3)
    }


def basket_result(codes, start, horizon, prices, calendar, end_day):
    if not codes:
        return {"state": "unavailable", "reason": "no_frozen_constituents"}
    returns = [future_result(code, start, horizon, prices, calendar, end_day)
               for code in codes]
    matured = [x for x in returns if x["state"] == "matured"]
    if any(x["state"] == "pending" for x in returns):
        # Coverage may be partial, but a future date has not yet matured.
        return {"state": "pending"}
    coverage = len(matured) / len(codes)
    if coverage < MIN_BASKET_COVERAGE:
        return {"state": "data_gap", "reason": "insufficient_constituent_coverage",
                "coverage": round(coverage, 4)}
    raw = mean(x["return_pct"] for x in matured)
    market = mean(x["market_return_pct"] for x in matured)
    return {"state": "matured", "target_date": matured[0]["target_date"],
            "constituent_count": len(codes), "covered_count": len(matured),
            "coverage": round(coverage, 4), "return_pct": round(raw, 3),
            "market_return_pct": round(market, 3),
            "excess_vs_market_pct": round(raw - market, 3)}


def compile_results(base=BASE) -> dict:
    days = archive_days(base)
    snapshots = {p.stem: load(p) for p in sorted((base / "prices").glob("????-??-??.json"))}
    if not days:
        return {"status": "COLLECTING", "archive_days": 0, "trend_episodes": 0}

    # Merge historical trading calendars so old matured signals do not disappear
    # from evaluation after the source 65-bar window rolls forward.
    calendar = sorted(set(d for price in snapshots.values()
                          for d in price.get("expected_market_calendar", [])
                          if d <= max(snapshots))) if snapshots else []
    last_price_day = max(snapshots) if snapshots else None
    registry_by_day = {day: load(folder / "universe.json") for day, folder in days}
    dates = [d for d, _ in days]

    @lru_cache(None)
    def legacy_sessions(day):
        """Only use archived SW3 evidence for continuity, never a theme's basket or label."""
        folder = base / "archive" / day
        book = load(folder / "trend_registry.json")
        if book.get("schema_version") != 2 or book.get("trade_date") != day:
            return set(), set()
        confirmed = {(r["industry_code"], ep["episode_id"]) for t in book["trends"]
                     for r in t.get("industry_assessments", []) if r.get("market_state") == "趋势确认"
                     for ep in (r.get("industry_lifecycle") or {}).get("episodes", [])[-1:]
                     if ep.get("episode_id")}
        path = folder / "trend_handoff.json"
        handoff = load(path) if path.is_file() else {}
        routed = {(e.get("industry_code"), e.get("episode_id")) for s in handoff.get("signals", [])
                  for e in s.get("industry_lifecycles", [])
                  if e.get("industry_code") in s.get("industry_codes", [])}
        return confirmed, (confirmed & routed if handoff.get("trade_date") == day else set())

    def event_start(name, day, record, *, recommendation=False):
        entry = {"trend_name": name, "start_date": day, "last_date": day}
        episode = record.get("episode_id")
        if episode:
            entry["episode_id"] = episode
        # At the change of granularity only, count the uninterrupted run before
        # the first SW3 observation. Keep start_date as the frozen pricing date.
        if episode and day in calendar:
            for prior in reversed(calendar[:calendar.index(day)]):
                if prior not in registry_by_day or name in registry_by_day[prior]:
                    break
                confirmed, routed = legacy_sessions(prior)
                if (name, episode) not in (routed if recommendation else confirmed):
                    break
                entry["continued_from"] = prior
                entry["prior_sessions"] = entry.get("prior_sessions", 0) + 1
        entry["recommended_sessions" if recommendation else "confirmed_sessions"] = 1 + entry.get("prior_sessions", 0)
        return entry

    def same_episode(record, event):
        # Names already match. Only legacy theme archives lack an industry episode.
        return record is not None and record.get("episode_id") == event.get("episode_id")

    # Only adjacent verified market sessions can establish a transition;
    # if a day was not archived, its unknown state is NEVER called failure.
    episodes, active = [], {}
    for day, _ in days:
        today = registry_by_day[day]
        for name in sorted(set(active) | set(today)):
            record = today.get(name)
            is_confirmed = bool(record and record["market_state"] == "趋势确认")
            prior = active.get(name)
            if prior:
                consecutive = (prior["last_date"] in calendar and day in calendar and
                               calendar.index(day) == calendar.index(prior["last_date"]) + 1)
                if not consecutive or not same_episode(record, prior):
                    prior["end_date"] = prior["last_date"]
                    prior["ending"] = "censored_data_gap"
                    active.pop(name)
                elif not is_confirmed:
                    prior["end_date"] = prior["last_date"]
                    prior["first_downgrade_date"] = day
                    prior["ending"] = "lost_confirmation"
                    active.pop(name)
            if is_confirmed:
                if name not in active:
                    entry = {**event_start(name, day, record), "end_date": None,
                             "first_downgrade_date": None, "ending": "right_censored",
                             "constituents": record["constituents"] if record.get("constituents_usable") else [],
                             "universe_issues": record.get("universe_issues", [])}
                    episodes.append(entry)
                    active[name] = entry
                elif active[name]["start_date"] != day:
                    active[name]["last_date"] = day
                    active[name]["confirmed_sessions"] += 1

    trends = []
    for ep in episodes:
        record = {k: v for k, v in ep.items() if k != "constituents"}
        record["frozen_constituent_count"] = len(ep["constituents"])
        record["one_day_confirmation"] = (ep["confirmed_sessions"] == 1
                                          if ep["ending"] == "lost_confirmation" else None)
        record["horizons"] = {
            str(h): basket_result(ep["constituents"], ep["start_date"], h,
                                  snapshots, calendar, last_price_day)
            if last_price_day else {"state": "pending"}
            for h in HORIZONS
        }
        trends.append(record)

    # Historical archives may include candidates; current handoff is confirmed-only.
    # A one-day recommendation disappearing from priority is different from
    # either loss of confirmation or formal thesis invalidation.
    recommendations, active_recommendations = [], {}
    for day, folder in days:
        today = registry_by_day[day]
        handoff_file = folder / "trend_handoff.json"
        handoff = load(handoff_file) if handoff_file.exists() else {}
        included = handoff.get("signals", [])
        recommended = ({code for r in included for code in r["industry_codes"]}
                       if handoff.get("schema_version") == 2 else
                       {r["trend_name"] for r in included if r.get("trend_name")})
        for name in sorted(set(active_recommendations) | recommended):
            prior = active_recommendations.get(name)
            record = today.get(name)
            if prior:
                consecutive = (prior["last_date"] in calendar and day in calendar and
                               calendar.index(day) == calendar.index(prior["last_date"]) + 1)
                if not consecutive or not same_episode(record, prior) or not handoff_file.exists():
                    prior["end_date"] = prior["last_date"]
                    prior["ending"] = "censored_data_gap"
                    active_recommendations.pop(name)
                elif name not in recommended:
                    prior["end_date"] = prior["last_date"]
                    prior["first_removed_date"] = day
                    prior["ending"] = "left_priority_not_failure"
                    active_recommendations.pop(name)
            if name in recommended and record is not None:
                if name not in active_recommendations:
                    entry = {
                        **event_start(name, day, record, recommendation=True), "end_date": None,
                        "first_removed_date": None, "ending": "right_censored",
                        "initial_market_state": record.get("market_state"),
                        "constituents": record["constituents"] if record.get("constituents_usable") else [],
                        "universe_issues": record.get("universe_issues", [])
                    }
                    recommendations.append(entry)
                    active_recommendations[name] = entry
                elif active_recommendations[name]["start_date"] != day:
                    active_recommendations[name]["last_date"] = day
                    active_recommendations[name]["recommended_sessions"] += 1

    def trace_lifecycle(ep):
        name = ep["trend_name"]
        trail = [{"date": d, "market_state": rows[name].get("market_state"),
                  "lifecycle_status": rows[name].get("lifecycle_status")}
                 for d, rows in registry_by_day.items()
                 if d >= ep["start_date"] and same_episode(rows.get(name), ep)]
        first_invalid = next((item["date"] for item in trail
                              if item["market_state"] == "失效" or
                              item["lifecycle_status"] == "已失效"), None)
        return {"state_timeline": trail, "first_invalidated_date": first_invalid}

    recommendation_rows = []
    for ep in recommendations:
        row = {k: v for k, v in ep.items() if k != "constituents"}
        row["frozen_constituent_count"] = len(ep["constituents"])
        row["one_day_recommendation"] = (
            ep["recommended_sessions"] == 1
            if ep["ending"] == "left_priority_not_failure" else None)
        row.update(trace_lifecycle(ep))
        row["horizons"] = {
            str(h): basket_result(ep["constituents"], ep["start_date"], h,
                                  snapshots, calendar, last_price_day)
            if last_price_day else {"state": "pending"} for h in HORIZONS
        }
        recommendation_rows.append(row)

    for row in trends:
        row.update(trace_lifecycle(row))

    matured = lambda rows, horizon: [
        r["horizons"][str(horizon)]["excess_vs_market_pct"] for r in rows
        if r["horizons"][str(horizon)]["state"] == "matured"
    ]
    closed = [r for r in trends if r["ending"] == "lost_confirmation"]
    closed_rec = [r for r in recommendation_rows if r["ending"] == "left_priority_not_failure"]
    summary = {
        "schema_version": 1,
        "status": "AVAILABLE",
        "as_of_trade_date": last_price_day,
        "first_archived_trade_date": dates[0],
        "last_archived_trade_date": dates[-1],
        "archive_days": len(days),
        "trend_episodes": len(trends),
        "recommendation_episodes": len(recommendation_rows),
        "closed_recommendations": len(closed_rec),
        "one_day_recommendations": sum(x["one_day_recommendation"] is True for x in closed_rec),
        "one_day_recommendation_pct": (round(
            100 * sum(x["one_day_recommendation"] is True for x in closed_rec) / len(closed_rec), 2)
            if closed_rec else None),
        "closed_confirmations": len(closed),
        "one_day_confirmations": sum(r["one_day_confirmation"] is True for r in closed),
        "one_day_confirmation_pct": (round(
            100 * sum(r["one_day_confirmation"] is True for r in closed) / len(closed), 2)
            if closed else None),
        "censored_confirmations": sum(r["ending"].startswith("censored") for r in trends),
        "method": "forward_only_close_to_close_observations_not_tradable_signals",
        "horizon_stats": {
            str(h): {
                "trend_matured": len(matured(trends, h)),
                "trend_avg_excess_vs_market_pct":
                    round(mean(matured(trends, h)), 3) if matured(trends, h) else None
            } for h in HORIZONS
        }
    }
    write(base / "results" / "summary.json", summary)
    write(base / "results" / "trends.json", {"schema_version": 1, "items": trends,
                                          "recommendations": recommendation_rows})
    print("VALIDATION_RESULTS_GENERATED", len(trends))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=None)
    parser.add_argument("--skip-capture", action="store_true")
    args = parser.parse_args()
    if not args.skip_capture:
        collect_prices(asof=args.date)
    print(json.dumps(compile_results(), ensure_ascii=False))


if __name__ == "__main__":
    main()
