#!/usr/bin/env python3
"""Compact auxiliary theme evidence from a versioned catalog and frozen daily quotes.

This module does NOT make trend/position/routing decisions.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from build_sector_discovery import THEME_CROSSCHECK_LIMIT, number, read_json, stock_features
from price_inputs import load_momentum_shards

TZ = ZoneInfo("Asia/Shanghai")
CODE_RE = re.compile(r"^S\d{6}$")


def _pct(n, d):
    return round(n / d, 4) if d else None


def _med(values):
    return round(median(values), 3) if values else None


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
    for theme in themes:
        tid, name = theme.get("theme_id"), theme.get("theme_name")
        if not tid or not name or tid in ids_seen or name in names_seen:
            raise ValueError("catalog_duplicate_or_missing_theme")
        ids_seen.add(tid)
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


def _sample_metrics(members, stock_data, *, history_coverage):
    """Compute each horizon from the valid stocks in this sample only."""
    rows = [stock_data[c] for c in sorted(members) if stock_data.get(c) is not None]
    minimum = max(3, math.ceil(len(rows) * history_coverage))
    metrics = {}
    for days in (1, 3, 5):
        values = [v for row in rows if (v := row.get(f"r{days}")) is not None]
        if days > 1 and len(values) < minimum:
            values = []
        metrics[f"median_return_{days}d_pct"] = _med(values)
        metrics[f"breadth_{days}d"] = _pct(sum(v > 0 for v in values), len(values))
    volumes = [row["volume"] for row in rows if (row.get("volume") or 0) > 0]
    metrics["median_volume_ratio_vs_20d"] = _med(volumes) if len(volumes) >= minimum else None
    return len(rows), metrics


def _industry_metrics(industry, members, stock_data, market_median):
    valid, metrics = _sample_metrics(members, stock_data, history_coverage=.8)
    med1, med3, med5 = (metrics[f"median_return_{d}d_pct"] for d in (1, 3, 5))
    persistent = bool(valid >= 5 and med1 is not None
                      and med1 > market_median and metrics["breadth_1d"] >= .6
                      and med3 is not None and med3 > 0 and metrics["breadth_3d"] >= .6
                      and med5 is not None and med5 > 0 and metrics["breadth_5d"] >= .5)
    return {
        "code": industry["code"], "name": industry.get("name"),
        "n": len(members), "valid": valid, **metrics,
        "persistent_structure_hint": persistent,
    }


def _theme_metrics(theme, groups, stock_data, market_median):
    industries = [i for i in theme["industries"] if i["role"] == "core"]
    core = [i["code"] for i in industries]
    related = [i["code"] for i in theme["industries"] if i["role"] == "related"]
    members = set().union(*(groups[code] for code in core))
    usable, pooled = _sample_metrics(members, stock_data, history_coverage=.6)
    core_count = len(members)
    coverage = _pct(usable, core_count)
    med1, med3, med5 = (pooled[f"median_return_{d}d_pct"] for d in (1, 3, 5))
    breadth = pooled["breadth_1d"]
    rs = round(med1 - market_median, 3) if med1 is not None else None
    accel = round(med3 - .6 * med5, 3) if med3 is not None and med5 is not None else None
    quality = ("LOW_SAMPLE" if core_count < 5 else
               "INSUFFICIENT_COVERAGE" if coverage is None or coverage < .8 else "OK")
    strong = bool(quality == "OK" and breadth >= .6 and med1 >= .5 and rs >= .8)
    emerging = bool(quality == "OK" and breadth >= .6 and med1 >= .35
                    and rs >= .3 and accel is not None and accel >= .35)
    channels = (["STRONG"] if strong else []) + (["EMERGING"] if emerging else [])
    industry_rows = [
        _industry_metrics(i, groups[i["code"]], stock_data, market_median)
        for i in industries
    ]
    valid_breadths = [x["breadth_1d"] for x in industry_rows if x["valid"] >= 5
                      and x["breadth_1d"] is not None]
    divergence = round(max(valid_breadths) - min(valid_breadths), 4) if len(valid_breadths) >= 2 else None
    return {
        "theme_id": theme["theme_id"], "theme_name": theme["theme_name"],
        "core_industry_codes": core, "related_industry_codes_not_scored": related,
        "core_industries": industry_rows, "core_stock_count": core_count,
        "usable_stock_count": usable, "quote_coverage": coverage,
        "sample_quality": quality, **pooled,
        "relative_strength_1d_vs_market_median_pct": rs,
        "acceleration_3d_vs_5d": accel, "industry_breadth_gap": divergence,
        "channels": channels
    }


def _percentile(values, value):
    """Cross-sectional midrank makes unlike metrics comparable."""
    if value is None:
        return 50.0
    from bisect import bisect_left, bisect_right
    ordered = sorted(x for x in values if x is not None)
    if len(ordered) < 2:
        return 50.0
    a, b = bisect_left(ordered, value), bisect_right(ordered, value)
    return 100 * (a + b - 1) / (2 * (len(ordered) - 1))


def _crosscheck_shortlist(sector_audit, groups, themes, taxonomy,
                          features, market_median, market_breadth, limit=THEME_CROSSCHECK_LIMIT,
                          persistence_seats=None):
    """Grouped top-ten: composite 5 + up to 5 persistent multi-industry hints.

    Only supplemental research prioritization; never produces trend/handoff status.
    """
    pool = []
    taxonomy_codes = {code for t in taxonomy for code in t["core_industry_codes"]}
    weights = {"relative_strength": 30, "breadth": 20,
               "industry_resonance": 25, "volume_participation": 15,
               "recent_structure": 10}

    def add(t, kind, name, identity):
        core = t["core_industry_codes"]
        members = set().union(*(groups.get(code, set()) for code in core))
        n = t["usable_stock_count"]
        if not t["channels"] or t["sample_quality"] not in ("OK", "SMALL_SAMPLE") or n < 3:
            return
        valid = [features[s] for s in sorted(members) if features.get(s) is not None]
        if len(valid) != n:
            raise ValueError("composite_membership_mismatch:" + identity)
        rising = sum(x["r1"] > 0 for x in valid)
        # Shrink 5/5 breadth toward market breadth; never grant a direct
        # bonus proportional to market-cap or number of listed companies.
        breadth = (rising + 8 * market_breadth) / (n + 8)
        sub = [r for r in t["core_industries"] if r["valid"] >= 3]
        strong_sub = [r for r in sub
                      if r["breadth_1d"] is not None and r["breadth_1d"] >= .6
                      and r["median_return_1d_pct"] is not None
                      and r["median_return_1d_pct"] > market_median]
        share = len(strong_sub) / len(sub) if sub else 0
        # Reward genuine cross-subindustry participation without excluding
        # focused single-industry surges.
        diversity = min(math.log1p(len(strong_sub)) / math.log(5), 1)
        resonance = share * (.6 + .4 * diversity)
        volume = t["median_volume_ratio_vs_20d"]
        activity = math.log(max(float(volume), .05)) if volume is not None else None
        d3, d5 = t["median_return_3d_pct"], t["median_return_5d_pct"]
        recent = d3 + .5 * d5 if d3 is not None and d5 is not None else None
        pool.append({
            "source_id": identity, "name": name, "kind": kind,
            "industry_codes": core, "channels": t["channels"],
            "sample_quality": t["sample_quality"],
            "usable_stock_count": n, "advancing_count": rising,
            "industry_count": len(sub), "strong_industry_count": len(strong_sub),
            "persistent_industry_count": sum(
                r["persistent_structure_hint"] for r in sub),
            "industry_evidence": [
                {"industry_code": r["code"], "industry_name": r["name"],
                 "member_count": r["n"], "usable_count": r["valid"],
                 "median_return_1d_pct": r["median_return_1d_pct"],
                 "median_return_3d_pct": r["median_return_3d_pct"],
                 "median_return_5d_pct": r["median_return_5d_pct"],
                 "breadth_1d": r["breadth_1d"], "breadth_3d": r["breadth_3d"],
                 "breadth_5d": r["breadth_5d"],
                 "median_volume_ratio_vs_20d": r["median_volume_ratio_vs_20d"],
                 "persistent_structure_hint": r["persistent_structure_hint"]}
                for r in t["core_industries"]],
            "relative_strength_1d_vs_market_median_pct":
                t["relative_strength_1d_vs_market_median_pct"],
            "advance_ratio": t["breadth_1d"],
            "median_return_1d_pct": t["median_return_1d_pct"],
            "median_return_3d_pct": d3, "median_return_5d_pct": d5,
            "median_volume_ratio_vs_20d": volume,
            "volume_evidence_basis": "PRICE_VOLUME_PROXY" if activity is not None else "UNVERIFIED",
            "_members": members,
            "_metrics": {
                "relative_strength": t["relative_strength_1d_vs_market_median_pct"],
                "breadth": breadth, "industry_resonance": resonance,
                "volume_participation": activity, "recent_structure": recent},
        })

    for t in themes + taxonomy:
        add(t, t["evidence_group_type"], t["theme_name"],
            t["evidence_group_type"] + ":" + t["theme_id"])

    if sector_audit is not None:
        for row in sector_audit["sectors"]:
            if row.get("kind") != "industry":
                continue
            code = row["id"].split(":", 1)[1]
            members = groups.get(code, set())
            if code not in groups or len(members) != row["member_count"]:
                raise ValueError("sector_audit_industry_membership_mismatch:" + code)
            # Fallback only when SW2 taxonomy is absent/incomplete; a single
            # SW3 must not compete with its already available SW2 parent.
            if code not in taxonomy_codes:
                t = _theme_metrics(
                    {"theme_id": code, "theme_name": row["name"],
                     "industries": [{"code": code, "role": "core"}]},
                    groups, features, market_median)
                if 3 <= len(members) <= 4 and t["sample_quality"] == "LOW_SAMPLE":
                    t["sample_quality"] = "SMALL_SAMPLE"
                # This fallback reuses the already date-validated L3 signal;
                # recomputing its STRONG channel against a different market
                # sample can silently erase a legitimate discovery hint.
                t["channels"] = row.get("channels", [])
                add(t, "SW3_FALLBACK", row["name"], row["id"])

    references = {factor: [p["_metrics"][factor] for p in pool
                           if p["_metrics"][factor] is not None]
                  for factor in weights}
    for item in pool:
        breakdown = {factor: round(_percentile(references[factor],
                                               item["_metrics"][factor]), 2)
                     for factor in weights}
        total = round(sum(weights[f] * breakdown[f] / 100 for f in weights), 3)
        item["score"] = total
        item["review_priority_score"] = round(
            total * min(item["usable_stock_count"] / 5, 1), 3)
        item["component_scores"] = breakdown
        item["component_weights"] = dict(weights)
        del item["_metrics"]
    pool.sort(key=lambda row: (-row["review_priority_score"],
                               -row["score"], row["source_id"]))
    selected = []

    def append_distinct(candidates, capacity, track):
        for item in candidates:
            if len(selected) >= capacity:
                break
            member_set = item["_members"]
            if any(member_set and old and
                   len(member_set & old) / len(member_set | old) >= .85
                   for _, old in selected):
                continue
            if any(item["source_id"] == prior["source_id"] for prior, _ in selected):
                continue
            lead = {k: v for k, v in item.items() if k != "_members"}
            lead["selection_track"] = track
            selected.append((lead, member_set))

    # One-day market-wide surges can occupy the entire composite ranking.
    # Reserve up to half the ten independent *theme* slots for multi-L3
    # price persistence hints. This is not a trend confirmation gate.
    sustained_seats = (limit // 2 if persistence_seats is None
                       else min(max(0, persistence_seats), limit))
    append_distinct(pool, limit - sustained_seats, "COMPOSITE")
    sustained = sorted(
        (x for x in pool if x["persistent_industry_count"] >= 2),
        key=lambda x: (-x["persistent_industry_count"],
                       -(x["median_return_3d_pct"] or 0),
                       -x["review_priority_score"], x["source_id"]))
    append_distinct(sustained, limit, "MULTI_L3_PERSISTENCE")
    append_distinct(pool, limit, "COMPOSITE_FILL")
    return [dict(item, rank=i + 1) for i, (item, _) in enumerate(selected)]


def build(latest, industry_index, structure, catalog, sector_audit=None,
          max_research=THEME_CROSSCHECK_LIMIT, max_unmapped=8, retrospective=False,
          crosscheck_limit=THEME_CROSSCHECK_LIMIT, persistence_seats=None):
    trade_date = str(latest.get("trade_date") or "")
    if not trade_date or latest.get("market_status") != "closed":
        raise ValueError("completed_market_session_required")
    if str(structure.get("reference_trade_date") or "") != trade_date:
        raise ValueError("structure_date_mismatch")
    if max_research < 1 or max_unmapped < 0 or crosscheck_limit < 1:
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
    features = {code: stock_features(code, latest, structure, trade_date) for code in stock_codes}
    valid = [row["r1"] for row in features.values() if row is not None]
    if not valid or len(valid) / len(stock_codes) < .9:
        raise ValueError("mapped_quote_coverage_below_90pct")
    market_median = median(valid)

    detailed = [_theme_metrics(theme, groups, features, market_median)
                for theme in catalog["themes"]]
    for row in detailed:
        row["evidence_group_type"] = "RESEARCH_THEME"
    taxonomy = [
        _theme_metrics(
            {"theme_id": group["group_id"], "theme_name": group["group_name"],
             "industries": group["industries"]}, groups, features, market_median)
        for group in (catalog.get("base_industry_groups") or [])
    ]
    for row in taxonomy:
        row["evidence_group_type"] = "SW_L2_TAXONOMY"
    eligible = [x for x in detailed if x["channels"]]
    taxonomy_eligible = [x for x in taxonomy if x["channels"]]
    # Evidence review ordering only; NEVER a formal trend or new-position rank.
    def candidate_key(t):
        return (
            "STRONG" not in t["channels"],
            -(t["relative_strength_1d_vs_market_median_pct"] or 0),
            -(t["breadth_1d"] or 0), t["theme_id"]
        )
    eligible.sort(key=candidate_key)
    taxonomy_eligible.sort(key=candidate_key)
    # Guarantee some taxonomy leads survive into the compact shortlist without
    # suppressing the curated cross-industry/theme seeds. Avoid near-identical
    # core stock sets getting two review slots.
    taxonomy_reserve = min(max_research // 3, len(taxonomy_eligible))
    chosen = []
    def append_nonduplicate(items, capacity):
        for item in items:
            if len(chosen) >= capacity:
                break
            item_codes = set(item["core_industry_codes"])
            is_duplicate = any(
                len(item_codes & set(prior["core_industry_codes"])) /
                len(item_codes | set(prior["core_industry_codes"])) >= .85
                for prior in chosen
            )
            if not is_duplicate:
                chosen.append(item)
    append_nonduplicate(eligible, max_research - taxonomy_reserve)
    curated_before_taxonomy = len(chosen)
    append_nonduplicate(taxonomy_eligible, max_research)
    append_nonduplicate(eligible, max_research)
    candidates = chosen
    def brief(t):
        return {k: v for k, v in t.items() if k not in ("core_industries",)}
    research = [brief(t) for t in candidates]
    # Only this final list is handed to the model for supplemental cross-checking.
    crosscheck = _crosscheck_shortlist(
        sector_audit, groups, detailed, taxonomy, features,
        market_median, sum(x > 0 for x in valid) / len(valid),
        limit=crosscheck_limit, persistence_seats=persistence_seats)

    # A strongly divergent SW3 gets its own evidence-review hint even when
    # covered by a weak SW2 taxonomy group. These hints NEVER enter the
    # grouped top-ten, change ranking, or decide formal D1/trend states.
    sw3_independent_review_hints = []
    if sector_audit is not None and taxonomy:
        parent_by_code = {
            industry["code"]: (group["group_name"], group["group_id"])
            for group in (catalog.get("base_industry_groups") or [])
            for industry in group["industries"]
        }
        taxonomy_by_id = {group["theme_id"]: group for group in taxonomy}
        def channel_strength(channels):
            return 2 if "STRONG" in channels else 1 if "EMERGING" in channels else 0
        for row in sector_audit.get("sectors") or []:
            if (row.get("kind") != "industry"
                    or row.get("sample_quality") not in {"OK", "SMALL_SAMPLE"}
                    or row.get("usable_count", row.get("member_count", 0)) < 3):
                continue
            code = str(row.get("id") or "").removeprefix("industry:")
            parent_info = parent_by_code.get(code)
            if parent_info is None:
                continue
            parent = taxonomy_by_id[parent_info[1]]
            channels = row.get("channels") or []
            if channel_strength(channels) <= channel_strength(parent["channels"]):
                continue
            sw3_independent_review_hints.append({
                "industry_code": code, "industry_name": row["name"],
                "parent_group_name": parent_info[0],
                "parent_channels": parent["channels"], "channels": channels,
                "member_count": row["member_count"],
                "median_return_1d_pct": row.get("median_1d_pct"),
                "median_return_3d_pct": row.get("median_3d_pct"),
                "median_return_5d_pct": row.get("median_5d_pct"),
                "advance_ratio": row.get("advance_ratio"),
                "relative_1d_vs_market_median_pct":
                    row.get("relative_1d_vs_market_median_pct"),
                "sector_audit_reason": row.get("reason"),
                "automatic_trend_admission": False,
            })
        sw3_independent_review_hints.sort(key=lambda row: row["industry_code"])

    identity = {}
    for theme in catalog["themes"]:
        for n in [theme["theme_name"], *(theme.get("aliases") or [])]:
            if n in identity and identity[n] != theme["theme_id"]:
                raise ValueError("alias_collision:" + n)
            identity[n] = theme["theme_id"]
    # Keep alias collision validation, but do not load any prior trend registry.
    # Every theme metric below depends solely on dated market inputs/catalog.

    unmapped, total_unmapped = [], 0
    # 'Unmapped' means not yet in a CURATED RESEARCH THEME, even though
    # every SW-L3 sector has a stable baseline taxonomy group.
    covered_sectors = {i["code"] for t in catalog["themes"] for i in t["industries"]}
    if sector_audit:
        rows = sorted(
            (r for r in (sector_audit.get("sectors") or [])
             if r.get("kind") == "industry" and r.get("channels")
             and r.get("sample_quality") == "OK"
             and str(r.get("id") or "").split(":")[-1] not in covered_sectors),
            key=lambda r: (-r.get("score", 0), r.get("id", ""))
        )
        total_unmapped = len(rows)
        unmapped = [
            {"industry_code": r["id"].split(":", 1)[1], "industry_name": r["name"],
             "channels": r["channels"], "member_count": r["member_count"],
             "median_return_1d_pct": r["median_1d_pct"],
             "advance_ratio": r["advance_ratio"],
             "relative_strength_1d_vs_market_median_pct":
                 r["relative_1d_vs_market_median_pct"],
             "note": "Not yet linked to a curated research theme (SW L2 taxonomy is still covered); independent research is required; not an automatic trend signal."}
            for r in rows[:max_unmapped]
        ]
    status = "RETROSPECTIVE_MAPPING_SMOKE" if is_retrospective else "COMPLETE"
    return {
        "schema_version": 1, "result_kind": "a_share_theme_evidence_snapshot",
        "trade_date": trade_date, "generated_at": datetime.now(TZ).isoformat(),
        "status": status, "no_trade_signal": True, "auxiliary_only": True,
        "decision_authority": "independent_model_research_only",
        "catalog_version": catalog["catalog_version"],
        "catalog_as_of_date": catalog["catalog_as_of_date"],
        "mapping_semantics": "curated_theme_plus_SW_L2_taxonomy;core_only_deduplicated_stocks;related_research_only",
        "candidate_types": ["RESEARCH_THEME", "SW_L2_TAXONOMY"],
        "point_in_time_eligible": not is_retrospective,
        "scan_summary": {
            "industry_universe_count": len(groups), "themes_evaluated": len(detailed),
            "taxonomy_groups_evaluated": len(taxonomy),
            "taxonomy_covered_level3_industries": len(groups) if taxonomy else 0,
            "research_themes_with_eligible_quant_signals": len(eligible),
            "taxonomy_groups_with_eligible_quant_signals": len(taxonomy_eligible),
            "themes_with_eligible_quant_signals": len(eligible),
            "research_candidates_returned": len(research),
            "curated_candidates_returned": sum(x["evidence_group_type"] == "RESEARCH_THEME"
                                                for x in research),
            "taxonomy_candidates_returned": sum(x["evidence_group_type"] == "SW_L2_TAXONOMY"
                                                 for x in research),
            "research_candidates_deferred": len(eligible) + len(taxonomy_eligible) - len(research),
            "unmapped_industry_alert_count": len(unmapped),
            "unmapped_eligible_industry_count": total_unmapped,
            "invalid_or_low_sample_themes": sum(t["sample_quality"] != "OK" for t in detailed),
            "sector_audit_status": "MATCHED" if sector_audit else "UNAVAILABLE",
            "all_theme_detail_retention": "computed_in_memory_not_persisted",
            "sw3_independent_review_hint_count": len(sw3_independent_review_hints),
            "crosscheck_shortlist_count": len(crosscheck),
            "crosscheck_limit": crosscheck_limit,
            "crosscheck_scoring": "SW2_AND_VERIFIED_THEME_COMPOSITE_30_20_25_15_10"
        },
        "research_candidates": research,
        "crosscheck_shortlist": crosscheck,
        "sw3_independent_review_hints": sw3_independent_review_hints,
        "unmapped_industry_alerts": unmapped,
        "disclaimer": "Quantitative cross-check and gap detection only. No T0/T1/T2, trade signal, formal theme rank, or handoff."
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--latest", default="data/latest.json")
    p.add_argument("--industry-index", default="data/research/company_industry_index.json")
    p.add_argument("--shard-dir", default="data/shards")
    p.add_argument("--catalog", default="research/theme_industry_catalog.json")
    p.add_argument("--sector-audit", default="data/research/sector_discovery_audit.json")
    p.add_argument("--output", default="data/research/theme_evidence_snapshot.json")
    p.add_argument("--max-research", type=int, default=THEME_CROSSCHECK_LIMIT)
    p.add_argument("--max-unmapped", type=int, default=8)
    p.add_argument("--allow-retrospective-smoke", action="store_true")
    args = p.parse_args()
    output = Path(args.output)
    if args.allow_retrospective_smoke and output.resolve() == Path(
            "data/research/theme_evidence_snapshot.json").resolve():
        p.error("retrospective smoke cannot overwrite the production evidence snapshot")
    catalog = read_json(args.catalog)
    audit = read_json(args.sector_audit) if Path(args.sector_audit).exists() else None
    snapshot = build(read_json(args.latest), read_json(args.industry_index),
                     load_momentum_shards(read_json(args.latest)["trade_date"], args.shard_dir), catalog, audit,
                     args.max_research, args.max_unmapped, args.allow_retrospective_smoke)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(json.dumps({"trade_date": snapshot["trade_date"], "status": snapshot["status"],
                      "evaluated": snapshot["scan_summary"]["themes_evaluated"],
                      "candidates": len(snapshot["research_candidates"]),
                      "unmapped": len(snapshot["unmapped_industry_alerts"]),
                      "composite_top10": [
                          {"name": x["name"], "score": x["score"],
                           "source_id": x["source_id"]}
                          for x in snapshot["crosscheck_shortlist"]]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
