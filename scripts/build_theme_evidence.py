#!/usr/bin/env python3
"""One post-freeze SW3 shortlist. Themes and SW2 supply peer evidence only.

This module does NOT make trend/position/routing decisions.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import median
from typing import NamedTuple
from zoneinfo import ZoneInfo

from build_history import normalized_volume
from build_sector_discovery import (SW3_CROSSCHECK_LIMIT, load_daily_history, number,
                                    read_json, stock_features)
from price_inputs import load_momentum_shards

TZ = ZoneInfo("Asia/Shanghai")
MIN_OWN_SCORE = 65.0
WINDOW = 5
VOLUME_LOOKBACK = 20
CODE_RE = re.compile(r"^S\d{6}$")


def _industry_map(industry_index):
    groups, names = defaultdict(set), {}
    company_map = industry_index.get("companies")
    if not isinstance(company_map, dict) or not company_map:
        raise ValueError("industry_universe_missing")
    for stock, item in company_map.items():
        if item.get("mapping_status") != "mapped":
            continue
        sector, sector_name = str(item.get("industry_code") or ""), item.get("sw_level3_name")
        if not CODE_RE.fullmatch(sector) or not sector_name:
            continue
        if sector in names and names[sector] != sector_name:
            raise ValueError("industry_name_collision:" + sector)
        names[sector] = sector_name
        groups[sector].add(str(stock).zfill(6))
    return groups, names


def _current_catalog(catalog, industry_index, names):
    """Use weekly SW parents for the actual universe. Never change curated links on disk."""
    if industry_index.get("source") != "swsresearch_sw2021":
        return catalog
    parents = {}
    for item in industry_index["companies"].values():
        if item.get("mapping_status") == "mapped":
            parents[item["sw_level2_code"]] = item["sw_level2_name"]
    groups = {}
    for code, name in sorted(names.items()):
        parent = code[:5]
        group = groups.setdefault(parent, {
            "group_id": "sw_l2_" + parent[1:], "group_name": parents[parent],
            "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": parent[1:] + "00",
            "industry_count": 0, "industries": []})
        group["industries"].append({"code": code, "name": name, "role": "core"})
        group["industry_count"] += 1

    # A known classification can have no mainland main-board constituents.
    absent = {i["code"] for g in catalog["base_industry_groups"]
              for i in g["industries"]} - names.keys()
    themes = []
    for theme in catalog["themes"]:
        rows = [r for r in theme["industries"] if r["code"] not in absent]
        if any(r["role"] == "core" for r in rows):
            themes.append(dict(theme, industries=rows))
    return dict(catalog, themes=themes, base_industry_groups=list(groups.values()))


def _validate_catalog(catalog, trade_date, index_names, retrospective):
    if catalog.get("schema_version") != 1 or catalog.get("result_kind") != "a_share_static_theme_industry_catalog":
        raise ValueError("catalog_invalid_schema")
    if catalog.get("authority") != "AUXILIARY_ONLY":
        raise ValueError("catalog_cannot_be_authoritative")
    asof = str(catalog.get("catalog_as_of_date") or "")
    try:
        date.fromisoformat(asof)
    except ValueError as exc:
        raise ValueError("catalog_invalid_asof_date") from exc
    if asof > trade_date and not retrospective:
        raise ValueError("catalog_created_after_trade_date_point_in_time_violation")
    themes = catalog.get("themes")
    if not isinstance(themes, list) or not themes:
        raise ValueError("catalog_empty")
    names_seen, ids_seen = set(), set()
    identities = {}
    for theme in themes:
        tid, name = theme.get("theme_id"), theme.get("theme_name")
        if not tid or not name or tid in ids_seen or name in names_seen:
            raise ValueError("catalog_duplicate_or_missing_theme")
        ids_seen.add(tid)
        for alias in [name, *(theme.get("aliases") or [])]:
            if alias in identities and identities[alias] != tid:
                raise ValueError("alias_collision:" + alias)
            identities[alias] = tid
        names_seen.add(name)
        code_seen, core_count = set(), 0
        for row in theme.get("industries") or []:
            code = row.get("code")
            if not isinstance(code, str) or not CODE_RE.fullmatch(code) or code in code_seen:
                raise ValueError("catalog_invalid_industry_code")
            if index_names.get(code) != row.get("name"):
                raise ValueError("catalog_industry_not_in_same_universe:" + code)
            if row.get("role") not in ("core", "related"):
                raise ValueError("catalog_invalid_industry_role")
            core_count += row["role"] == "core"
            code_seen.add(code)
        if not core_count:
            raise ValueError("catalog_theme_no_core:" + tid)
    # SW2021 second-level classification is a deterministic partition of
    # six-digit L3 industries. Never claim this partitions investment themes.
    base_groups = catalog.get("base_industry_groups") or []
    mapped_codes = set()
    ids = set()
    for group in base_groups:
        gid = group.get("group_id")
        sw2 = group.get("sw_level2_code")
        if not gid or gid in ids or group.get("group_kind") != "SW_L2_TAXONOMY":
            raise ValueError("taxonomy_invalid_group_identity")
        if not re.fullmatch(r"\d{6}", str(sw2)) or not str(sw2).endswith("00"):
            raise ValueError("taxonomy_invalid_level2_code")
        ids.add(gid)
        rows = group.get("industries") or []
        if len(rows) != group.get("industry_count") or not rows:
            raise ValueError("taxonomy_invalid_industry_count")
        for row in rows:
            code = row.get("code")
            if not isinstance(code, str) or not CODE_RE.fullmatch(code):
                raise ValueError("taxonomy_invalid_industry_code")
            if code[1:5] != sw2[:4]:
                raise ValueError("taxonomy_code_hierarchy_mismatch")
            if code in mapped_codes:
                raise ValueError("taxonomy_duplicate_industry:" + code)
            if index_names.get(code) != row.get("name"):
                raise ValueError("taxonomy_industry_not_in_same_universe:" + str(code))
            if row.get("role") != "core":
                raise ValueError("taxonomy_industries_must_be_core")
            mapped_codes.add(code)
    if base_groups and mapped_codes != set(index_names):
        raise ValueError("taxonomy_incomplete_level3_coverage")
    return asof > trade_date


class _Bar(NamedTuple):
    factor: float
    high_over_close: float
    volume: float


def _bar(row):
    """Use dated reference closes for returns and a single volume unit."""
    if not row or row.get("confidence") == "invalid":
        return None
    close, high, prior, low, opening = (
        number(row.get(k)) for k in ("close", "high", "prev_close", "low", "open"))
    volume = number(normalized_volume(row))
    if not all(v is not None and v > 0 for v in (close, high, prior, low, opening, volume)):
        return None
    return _Bar(close / prior, high / close, volume)


def _sessions(history, codes, trade_date):
    # One market calendar for every member. Never roll past a missing session
    # in an individual stock or count duplicate records as separate days.
    days = set()
    indexed = {}
    for code in codes:
        rows = {}
        for row in history.get(code, ()):
            day = row.get("date")
            if not isinstance(day, str) or day > trade_date:
                continue
            days.add(day)
            rows[day] = None if day in rows else row
        indexed[code] = rows
    dates = sorted(days)[-(WINDOW + VOLUME_LOOKBACK):]
    if len(dates) < WINDOW + VOLUME_LOOKBACK or dates[-1] != trade_date:
        raise ValueError("sw3_history_window_unavailable")
    return dates, indexed


def _observations(history, quotes, trade_date):
    """Produce inputs to industry medians, never classify individual leaders."""
    dates, indexed = _sessions(history, quotes, trade_date)
    benchmarks = [[] for _ in range(WINDOW)]
    samples = {}
    for code, rows in indexed.items():
        bars = [_bar(rows.get(day)) for day in dates]
        if quotes[code] is None:
            bars[-1] = None
        for values, bar in zip(benchmarks, bars[-WINDOW:]):
            if bar is not None:
                values.append(100 * (bar.factor - 1))
        if not all(bars[-(WINDOW + 1):]):
            continue
        # Each of the five sessions needs at least 15 valid prior volumes.
        if any(sum(b is not None for b in bars[i:i + VOLUME_LOOKBACK]) < 15
               for i in range(WINDOW)):
            continue
        volumes = [b.volume for b in bars[-(VOLUME_LOOKBACK + 1):-1] if b]
        moves = [100 * (b.factor - 1) for b in bars[-WINDOW:]]
        prices = [1.0]
        for bar in bars[-WINDOW:]:
            prices.append(prices[-1] * bar.factor)
        # Only the aggregate change in breakout breadth enters the cooling penalty.
        breaks = [prices[i] > prices[i - 1] * bars[i - 1].high_over_close + 1e-10 for i in (-2, -1)]
        samples[code] = {
            "moves": moves, "volume": bars[-1].volume / (sum(volumes) / len(volumes)),
            "r3": 100 * (prices[-1] / prices[-4] - 1),
            "r5": 100 * (prices[-1] - 1),
            "drawdown": 100 * (prices[-1] / max(prices[1:]) - 1),
            "breaks": breaks,
        }
    if not samples or not all(benchmarks):
        raise ValueError("sw3_history_unavailable")
    return dates, samples, [median(values) for values in benchmarks]


def _industry_rows(groups, samples, market):
    baseline3, baseline5 = (median(s[k] for s in samples.values()) for k in ("r3", "r5"))
    rows = {}
    for code, members in sorted(groups.items()):
        valid = [samples[c] for c in members if c in samples]
        n = len(valid)
        if n < max(3, math.ceil(.8 * len(members))):
            continue
        rs = [median(s["moves"][i] - base for s in valid) for i, base in enumerate(market)]
        breadth = [sum(s["moves"][i] > 0 for s in valid) / n for i in range(WINDOW)]
        breaks = [sum(s["breaks"][i] for s in valid) for i in (0, 1)]
        today = rs[-1] + market[-1]
        volume = median(s["volume"] for s in valid)
        r3, r5 = (median(s[k] for s in valid) for k in ("r3", "r5"))
        dd = median(s["drawdown"] for s in valid)
        rows[code] = {
            "n": n, "r1": today, "r3": r3, "r5": r5,
            "rs": rs[-1], "delta": rs[-1] - (rs[-3] + rs[-2]) / 2,
            "width": breadth[-1], "volume": volume,
            "vfit": volume if today > 0 else 1 / max(volume, .1),
            "rs3": r3 - baseline3, "rs5": r5 - baseline5, "dd": dd,
            "daysplus": sum(r > 0 for r in rs),
            "launch": today >= .35 and rs[-1] >= .30 and breadth[-1] >= .60,
            "continuation": ((r3 > baseline3 or r5 > baseline5)
                             and sum(r > 0 for r in rs[:-1]) >= 2 and rs[-1] >= -1 and dd >= -3),
            "stale": (min(rs[-3:-1]) >= .8 and min(breadth[-3:-1]) >= .6
                      and rs[-1] < min(rs[-3:-1]) and breaks[1] <= breaks[0]),
            "peer_ok": (rs[-1] > .3 and breadth[-1] >= .60
                        and sum(r > 0 for r in rs[-3:]) >= 2),
        }
    return rows


def _peers(rows, catalog):
    """A sibling appearing in multiple themes or SW2 contributes at most once."""
    peers = {code: set() for code in rows}
    siblings = defaultdict(set)
    for code in rows:
        siblings[code[:5]].add(code)
    groups = list(siblings.values())
    for theme in catalog["themes"]:
        groups.append({i["code"] for i in theme["industries"]
                       if i["role"] == "core" and i["code"] in rows})
    for group in groups:
        for code in group:
            peers[code].update(group - {code})
    return peers


def _shortlist(rows, names, groups, catalog, limit):
    peers = _peers(rows, catalog)
    # Midrank percentiles use all sample-qualified industries, including those
    # without a launch or continuation. Ties share the same percentile.
    ordered = {k: sorted(r[k] for r in rows.values())
               for k in ("rs", "delta", "width", "volume", "vfit", "rs3", "rs5", "dd", "daysplus")}
    qualified = []
    for code, row in rows.items():
        if not (row["launch"] or row["continuation"]):
            continue

        def p(key):
            values, v = ordered[key], row[key]
            return (bisect_left(values, v) + bisect_right(values, v)) / (2 * len(values))

        # Both paths use industry aggregates. Never reserve seats by path.
        scores = {}
        if row["launch"]:
            scores["LAUNCH"] = 100 * (
                .35 * p("rs") + .25 * p("width") + .20 * p("delta") + .20 * p("volume"))
        if row["continuation"]:
            scores["CONTINUATION"] = 100 * (
                .30 * p("rs3") + .20 * p("rs5") + .20 * p("daysplus")
                + .15 * p("dd") + .15 * p("vfit"))
        route = max(scores, key=scores.get)
        penalty = 4 if row["stale"] else 0
        own = scores[route] - penalty
        if own < MIN_OWN_SCORE:
            continue
        count = len(peers[code])
        agree = sum(rows[c]["peer_ok"] for c in peers[code])
        # Only a strict majority adds evidence. Shrink the bonus for small peer sets.
        bonus = 5 * max(0, (2 * agree - count) / (count + 2))
        qualified.append({
            "industry_code": code, "industry_name": names[code],
            "route": route, "score": own + bonus,
            "own_score": round(own, 4), "cooling_penalty": penalty,
            "peer_count": count, "agreeing_peer_count": agree, "peer_bonus": round(bonus, 4),
            "member_count": len(groups[code]), "usable_count": row["n"],
            "median_return_1d_pct": round(row["r1"], 3),
            "median_return_3d_pct": round(row["r3"], 3),
            "median_return_5d_pct": round(row["r5"], 3),
            "relative_1d_vs_market_median_pct": round(row["rs"], 3),
            "relative_3d_vs_market_median_pct": round(row["rs3"], 3),
            "relative_5d_vs_market_median_pct": round(row["rs5"], 3),
            "advance_ratio": round(row["width"], 4),
            "median_volume_ratio_vs_20d": round(row["volume"], 3),
            "median_drawdown_5d_pct": round(row["dd"], 3),
            "outperforming_days_5d": row["daysplus"],
            "automatic_trend_admission": False,
        })
    qualified.sort(key=lambda item: (-item["score"], item["industry_code"]))
    return [dict(item, rank=i, score=round(item["score"], 4))
            for i, item in enumerate(qualified[:limit], 1)], len(qualified)


def build(latest, industry_index, structure, catalog, sector_audit=None, *,
          daily_history, retrospective=False, crosscheck_limit=SW3_CROSSCHECK_LIMIT):
    trade_date = str(latest.get("trade_date") or "")
    if not trade_date or latest.get("market_status") != "closed":
        raise ValueError("completed_market_session_required")
    if str(structure.get("reference_trade_date") or "") != trade_date:
        raise ValueError("structure_date_mismatch")
    if type(crosscheck_limit) is not int or not 1 <= crosscheck_limit <= SW3_CROSSCHECK_LIMIT:
        raise ValueError("invalid_review_limits")
    groups, names = _industry_map(industry_index)
    catalog = _current_catalog(catalog, industry_index, names)
    is_retrospective = _validate_catalog(catalog, trade_date, names, retrospective)
    if sector_audit is not None and (
        sector_audit.get("trade_date") != trade_date or
        sector_audit.get("industry_count", 0) != len(groups)
    ):
        raise ValueError("sector_audit_date_or_coverage_mismatch")

    stock_codes = set().union(*groups.values())
    quotes = {code: stock_features(code, latest, structure, trade_date) for code in stock_codes}
    if not quotes or sum(q is not None for q in quotes.values()) / len(quotes) < .9:
        raise ValueError("mapped_quote_coverage_below_90pct")
    dates, samples, market = _observations(daily_history, quotes, trade_date)
    rows = _industry_rows(groups, samples, market)
    shortlist, qualified = _shortlist(rows, names, groups, catalog, crosscheck_limit)
    return {
        "schema_version": 2, "result_kind": "a_share_theme_evidence_snapshot",
        "trade_date": trade_date, "generated_at": datetime.now(TZ).isoformat(),
        "status": "RETROSPECTIVE_MAPPING_SMOKE" if is_retrospective else "COMPLETE",
        "no_trade_signal": True, "auxiliary_only": True,
        "decision_authority": "independent_model_research_only",
        "catalog_version": catalog["catalog_version"],
        "catalog_as_of_date": catalog["catalog_as_of_date"],
        "mapping_semantics": "SW_L3_ONLY;SW_L2_AND_CORE_THEME_PEERS_DEDUPLICATED_EX_SELF",
        "candidate_types": ["SW_L3"],
        "point_in_time_eligible": not is_retrospective,
        "scan_summary": {
            "industry_universe_count": len(groups),
            "themes_evaluated": len(catalog["themes"]),
            "taxonomy_groups_evaluated": len({code[:5] for code in groups}),
            "taxonomy_covered_level3_industries": len(groups),
            "sector_audit_status": "MATCHED" if sector_audit else "UNAVAILABLE",
            "history_start": dates[0], "signal_dates": dates[-WINDOW:],
            "sample_qualified_industries": len(rows),
            "qualified_before_limit": qualified,
            "crosscheck_shortlist_count": len(shortlist),
            "crosscheck_limit": crosscheck_limit, "min_own_score": MIN_OWN_SCORE,
            "crosscheck_scoring": "SW3_LAUNCH_OR_CONTINUATION_V1",
        },
        "crosscheck_shortlist": shortlist,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--latest", default="data/latest.json")
    p.add_argument("--industry-index", default="data/research/company_industry_index.json")
    p.add_argument("--shard-dir", default="data/shards")
    p.add_argument("--history-dir", default="data/history_shards")
    p.add_argument("--catalog", default="research/theme_industry_catalog.json")
    p.add_argument("--sector-audit", default="data/research/sector_discovery_audit.json")
    p.add_argument("--output", default="data/research/theme_evidence_snapshot.json")
    p.add_argument("--max-research", type=int, default=SW3_CROSSCHECK_LIMIT)
    p.add_argument("--allow-retrospective-smoke", action="store_true")
    args = p.parse_args()
    output = Path(args.output)
    if args.allow_retrospective_smoke and output.resolve() == Path(
            "data/research/theme_evidence_snapshot.json").resolve():
        p.error("retrospective smoke cannot overwrite the production evidence snapshot")
    latest, index = read_json(args.latest), read_json(args.industry_index)
    trade_date = latest["trade_date"]
    history = load_daily_history(
        (c for c, item in index["companies"].items() if item.get("mapping_status") == "mapped"),
        args.history_dir, trade_date)
    audit = read_json(args.sector_audit) if Path(args.sector_audit).exists() else None
    snapshot = build(latest, index, load_momentum_shards(trade_date, args.shard_dir),
                     read_json(args.catalog), audit, daily_history=history,
                     crosscheck_limit=args.max_research, retrospective=args.allow_retrospective_smoke)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                      encoding="utf-8")
    print(json.dumps({"trade_date": trade_date, "status": snapshot["status"],
                      "scan": snapshot["scan_summary"],
                      "sw3": [r["industry_code"] for r in snapshot["crosscheck_shortlist"]]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
