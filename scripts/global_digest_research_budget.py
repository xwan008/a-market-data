"""Deterministic, bounded model-facing view; source records stay in the same snapshot."""
from __future__ import annotations

import json
from collections import Counter
from global_digest_research_material import BOUNDARY

HARD_LIMIT = 80_000
TARGET_VIEW = 65_000
MAX_VIEW = 70_000
MAX_DESCRIPTION = 180
RECEIPT_RESERVE = 1_000
BATCH_MAX_CHARS = 5_000
BATCH_MAX_ROWS = 20


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def shorten(text, limit):
    if len(text) <= limit:
        return text
    cut = text[:limit]
    ends = [m.end() for m in BOUNDARY.finditer(cut)]
    if ends and ends[-1] >= limit * .6:
        cut = cut[:ends[-1]]
    return cut.rstrip()


def group_rows(rows, hot=False):
    """Only merge exact title+URL matches, preserving every original ID and origin."""
    groups = {}
    seen = {}
    counts = Counter()
    for i, row in enumerate(rows, 1):
        ref = ("H" if hot else "F") + str(i)
        title = row.get("title_raw" if hot else "title") or ""
        url = row.get("url")
        group = (row.get("platform") or "unknown") if hot else (
            (row.get("discovery_scope") or "unknown") + "/" +
            (row.get("source_id") or "unknown"))
        counts[group] += 1
        # No URL means no safe exact duplicate identity.
        key = (title, url) if title and url else (ref, None)
        if key in seen:
            item = seen[key]
            item["ids"].append(ref)
            if group not in item["origins"]:
                item["origins"].append(group)
            if not hot:
                material = row.get("research_material") or {}
                if len(material.get("text") or "") > len(item["material"].get("text") or ""):
                    item["material"] = material
                    item["material_id"] = ref
                for k, rel in enumerate(row.get("related_news") or [], 1):
                    entry = [ref + "." + str(k), rel["title"]]
                    if entry not in item["related"]:
                        item["related"].append(entry)
            continue
        item = {"ids": [ref], "title": title, "origins": [group]}
        if not hot:
            item.update(material=row.get("research_material") or {}, material_id=ref,
                        related=[[ref + "." + str(k), rel["title"]]
                                 for k, rel in enumerate(row.get("related_news") or [], 1)])
        seen[key] = item
        groups.setdefault(group, []).append(item)
    return groups, counts


def batch_manifest(groups):
    result = {}
    for key, rows in groups.items():
        ranges = []
        start = 0
        while start < len(rows):
            end = start + 1
            while end < len(rows) and end-start < BATCH_MAX_ROWS:
                if len(compact_json(rows[start:end+1])) > BATCH_MAX_CHARS:
                    break
                end += 1
            ranges.append([start, end, len(compact_json(rows[start:end]))])
            start = end
        result[key] = ranges
    return result


def calendar_row(row):
    """Keep exact time precision and source qualifiers without inventing a time."""
    packed = [row.get(k) for k in (
        "title", "beijing_at", "region", "schedule_kind", "source_url",
        "adjustments_verified")]
    extra = {key: row[key] for key in (
        "beijing_date", "local_start_date", "local_end_date", "timezone",
        "time_precision", "projection", "official_announcement_url")
        if key in row and row[key] is not None}
    if extra:
        packed.append(extra)
    return packed


def make_view(snapshot):
    feed, feed_counts = group_rows(snapshot["current_window_feed_candidates"])
    hot, hot_counts = group_rows(snapshot["domestic_topic_candidates"], hot=True)
    feed_total = sum(feed_counts.values())
    hot_total = sum(hot_counts.values())
    unique_feed = sum(map(len, feed.values()))
    unique_hot = sum(map(len, hot.values()))
    # Market and calendar rows already carry the data needed for correct reporting.
    # Source failures are statuses, not research items; no verbose raw errors.
    common = {
        "cutoff_at": snapshot["cutoff_at"],
        "markets": {key: [row.get(k) for k in (
            "price", "change_pct", "unit", "trade_date", "quote_at",
            "quote_type", "provider_symbol", "provider_name", "contract_month",
            "prior_reference_type", "source_url")]
            for key, row in snapshot["markets"].items()},
        "market_gaps": [[x.get("key"), x.get("reason")] for x in snapshot["gaps"]],
        "required_markets": snapshot["required_markets"],
        "calendar": [calendar_row(row) for row in snapshot["calendar_candidates"]],
        "calendar_status": snapshot["calendar_source_status"],
        "calendar_errors": {k: list(dict.fromkeys(v)) for k, v in snapshot.get("calendar_errors", {}).items()},
        "source_status": [[x.get(k) for k in ("name", "scope", "status")]
                          for x in snapshot["discovery_sources"]],
        "material_coverage": snapshot["material_coverage"],
        "source_selection": snapshot.get("source_selection", {}),
        "feed_counts": dict(feed_counts),
        "hot_counts": dict(hot_counts),
        "undated_clues": len(snapshot["unverified_feed_clues"]),
    }

    if snapshot.get("calendar_rechecks"):
        common["calendar_rechecks"] = snapshot["calendar_rechecks"]
        if snapshot.get("ism_monthly_rechecks"):
            common["ism_monthly_rechecks"] = snapshot["ism_monthly_rechecks"]
    discussion = snapshot.get("discussion")
    reserve = 0
    if discussion:
        common["discussion"] = discussion
        if discussion["refs"]:
            reserve = max(0, 10_000 - len(compact_json(discussion)))
    def pack(limit):
        # Full titles and all original IDs survive; group labels are shared.
        # Avoid serializing empty fields on hundreds of individual rows.
        def feed_row(item):
            m = item["material"]
            original = m.get("text") or ""
            short = shorten(original, limit)
            kind = "T" if not short else "E" if m.get("truncated") or len(short) < len(original) else "D"
            row = [item["ids"], item["title"], kind + short]
            extra = {}
            if len(item["origins"]) > 1:
                extra["o"] = item["origins"][1:]
            if short and item["material_id"] != item["ids"][0]:
                extra["m"] = item["material_id"]
            if item["related"]:
                extra["r"] = item["related"]
            if extra:
                row.append(extra)
            return row
        f = {key: [feed_row(x) for x in rows] for key, rows in feed.items()}
        h = {key: [[x["ids"], x["title"]] + ([x["origins"][1:]] if len(x["origins"]) > 1 else [])
                   for x in rows] for key, rows in hot.items()}
        return {**common, "description_limit": limit, "feed": f, "hot": h,
                "batch_manifest": {"feed": batch_manifest(f), "hot": batch_manifest(h)}}

    # Find the largest cap that fits the target. Never delete a title to fit.
    baseline = pack(0)
    baseline_chars = len(compact_json(baseline))
    stats = {"version": 1, "hard_limit": HARD_LIMIT, "target_view": TARGET_VIEW,
             "max_view": MAX_VIEW, "receipt_reserve": RECEIPT_RESERVE, "discussion_reserve": reserve,
             "feed_raw": feed_total, "feed_unique": unique_feed,
             "hot_raw": hot_total, "hot_unique": unique_hot, "title_only_chars": baseline_chars}
    if baseline_chars > MAX_VIEW:
        return None, {**stats, "status": "TITLE_BUDGET_EXCEEDED", "view_chars": 0,
                      "reference_budget": 0, "description_limit": 0}
    view = baseline
    lo, hi = 1, MAX_DESCRIPTION
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = pack(mid)
        if len(compact_json(candidate)) <= TARGET_VIEW - reserve:
            view = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    # Sentence-aware shortening is not strictly monotone at boundaries; the
    # final measured size is authoritative even if another cap might fit.
    size = len(compact_json(view))
    assert size <= MAX_VIEW
    stats["discussion_reserve"] = min(reserve, MAX_VIEW - size)
    return view, {**stats, "status": "OK", "view_chars": size,
                  "reference_budget": HARD_LIMIT - size - RECEIPT_RESERVE - stats["discussion_reserve"],
                  "description_limit": view["description_limit"]}


def attach_view(snapshot):
    snapshot["research_view"], snapshot["research_budget"] = make_view(snapshot)
    return snapshot


def references(snapshot, ids):
    """Compact selected references; IDs index original records, not dedup order."""
    result = {}
    for ref in dict.fromkeys(ids):
        prefix, number = ref[0], ref[1:].split(".")
        if prefix not in ("F", "H") or len(number) > 2 or not all(x.isdigit() and int(x) > 0 for x in number):
            raise ValueError("INVALID_REFERENCE_ID")
        rows = snapshot["current_window_feed_candidates" if prefix == "F" else "domestic_topic_candidates"]
        row = rows[int(number[0])-1]
        if len(number) == 2:
            if prefix != "F":
                raise ValueError("INVALID_RELATED_REFERENCE")
            rel = row["related_news"][int(number[1])-1]
            result[ref] = [row.get("source"), rel["url"], row.get("published_at")]
        else:
            result[ref] = [row.get("source"), row.get("url"),
                           row.get("published_at") if prefix == "F" else row.get("observed_at")]
    budget = snapshot["research_budget"]
    if budget["status"] != "OK" or len(compact_json(result)) > budget["reference_budget"]:
        raise ValueError("REFERENCE_BUDGET_EXCEEDED")
    return result
