"""Score only the frozen selection. Registry order breaks ties and never changes."""
from math import fsum
from statistics import mean, median

if __package__:
    from . import trend_health
    from .industry_lifecycle import industry_route_confirmed
else:
    import trend_health
    from industry_lifecycle import industry_route_confirmed


WEIGHTS = {"structure": .30, "relative": .25, "breadth": .20, "price_volume": .15, "industry": .10}
PENALTY = {"正常/未触发": 0, "放缓": 5, "衰减": 10, "高风险": 15}
DRIVER = {"SUSTAINED_DRIVER": 50, "COMMODITY_SUPPLY": 50, "EVENT": 25, "UNVERIFIED": 0}


def eligible_industries(theme):
    return [row for row in theme.get("industry_assessments") or [] if industry_route_confirmed(row)]


def selection_error(theme):
    """Apply the same eligibility and exclusion rule at migration and publication."""
    eligible = theme.get("lifecycle_status") != "已失效" and eligible_industries(theme)
    if theme.get("in_new_position_priority") is True:
        return None if eligible else "industry_priority_ineligible"
    reason = theme.get("priority_exclusion_reason")
    if eligible and (not isinstance(reason, str) or len(reason.strip()) < 12):
        return "industry_priority_exclusion_unexplained"


def _selected(registry):
    selected = [t for t in registry["trends"] if t.get("in_new_position_priority") is True]
    if len(selected) > 3:
        raise ValueError("priority_selection_over_limit")
    return selected


def _metrics(row):
    series = (row.get("daily_structure") or {}).get("series", [])[-3:]
    m3, m5 = row.get("median_3d_pct"), row.get("median_5d_pct")
    if len(series) != 3 or not all(map(trend_health.finite, (m3, m5))):
        return None
    relative, price_volume = [], []
    for bar in series:
        r, p = bar.get("relative_1d_vs_market_median_pct"), bar.get("median_1d_pct")
        volume = bar.get("median_volume_ratio_vs_prior_20d")
        if not all(map(trend_health.finite, (r, p, volume))) or volume < 0:
            return None
        relative.append(r)
        price_volume.append(p * min(volume, 2))
    return m3, m5, mean(relative), mean(price_volume)


def _market(sector, day):
    if (sector.get("trade_date") != day or sector.get("scan_scope") != "MAPPED_SW_LEVEL3_ONLY"
            or len(trend_health.expected_sessions(sector)) < 3):
        raise ValueError("priority_market_date_or_scope")
    rows = [s for s in sector["sectors"] if s.get("kind") == "industry"]
    by_code = {s["id"].removeprefix("industry:"): s for s in rows}
    if (len(by_code) != len(rows) or len(rows) != sector.get("industry_count")
            or any(not row["id"].startswith("industry:S") for row in rows)):
        raise ValueError("priority_market_coverage")
    metrics = {code: _metrics(row) for code, row in by_code.items()}
    reference = [m for code, m in metrics.items() if m and by_code[code]["sample_quality"] == "OK"]
    if not reference:
        raise ValueError("priority_reference_unavailable")

    def factors(code):
        values = metrics.get(code)
        if not values:
            raise ValueError("priority_metrics_unavailable:" + code)
        row = by_code[code]
        breadth = (row.get("breadth_3d"), row.get("breadth_5d"))
        if not all(trend_health.finite(b) and 0 <= b <= 1 for b in breadth):
            raise ValueError("priority_breadth_unavailable:" + code)
        # Mid-rank against the same day's complete reference, including ties.
        ranks = [100 * mean((r[j] < v) + .5 * (r[j] == v) for r in reference)
                 for j, v in enumerate(values)]
        return dict(structure=mean(ranks[:2]), relative=ranks[2],
                    breadth=100 * mean(breadth), price_volume=ranks[3])

    return factors


def _score(factors, observations):
    if set(factors) != set(WEIGHTS) or not all(
            trend_health.finite(v) and 0 <= v <= 100 for v in factors.values()):
        raise ValueError("invalid_priority_factors")
    base = fsum(factors[k] * w for k, w in WEIGHTS.items())
    penalty = median(PENALTY[o["health"]] if o["status"] == "ASSESSED" else 0
                     for o in observations)
    return dict(factors=factors, base=base, health_penalty=penalty, total=base - penalty)


def calculate_scores(registry, health, sector):
    selected = _selected(registry)
    if not selected:
        return {}
    if health["trade_date"] != registry["trade_date"]:
        raise ValueError("priority_health_date_mismatch")
    factors = _market(sector, registry["trade_date"])
    scores = {}
    for theme in selected:
        driver = DRIVER[theme["confirmation_audit"]["catalyst_kind"]]
        industries = eligible_industries(theme)
        rows = [dict(factors(row["industry_code"]),
                     industry=driver + (50 if row["benefit_level"] == "CORE" else 25))
                for row in industries]
        if not rows:
            raise ValueError("priority_without_confirmed_industry")
        components = {key: median(row[key] for row in rows) for key in WEIGHTS}
        observations = [trend_health.handoff_observation(row, health) for row in industries]
        scores[theme["episode_id"]] = _score(components, observations)
    return scores


def rank_selected(registry, health, sector):
    """Replace derived output on every close/revision, never trust ranks from the draft."""
    scores = calculate_scores(registry, health, sector)
    registry["priority_scores"] = scores
    for theme in registry["trends"]:
        if theme.get("priority_rank") is not None and theme.get("in_new_position_priority") is not True:
            theme.pop("priority_rank")
    ordered = sorted(_selected(registry), key=lambda t: -scores[t["episode_id"]]["total"])
    for rank, theme in enumerate(ordered, 1):
        theme["priority_rank"] = rank


def ordered_selection(registry, observations=None):
    """Project stored ranks and independently check descending score and stable ties."""
    selected = _selected(registry)
    scored = "priority_scores" in registry
    if scored:
        _verify_scores(registry, selected, registry["priority_scores"], observations)
    elif not any("priority_rank" in t for t in selected):
        return selected

    ordered = [None] * len(selected)
    keys = [None] * len(selected)
    for index, theme in enumerate(selected):
        rank = theme.get("priority_rank")
        if type(rank) is not int or not 1 <= rank <= len(selected) or ordered[rank - 1] is not None:
            raise ValueError("priority_rank_mismatch")
        ordered[rank - 1] = theme
        total = registry["priority_scores"][theme["episode_id"]]["total"] if scored else 0
        keys[rank - 1] = (-total, index)
    if any(a >= b for a, b in zip(keys, keys[1:])):
        raise ValueError("priority_rank_mismatch")
    return ordered


def _verify_scores(registry, selected, scores, observations):
    if (not isinstance(scores, dict) or set(scores) != {t["episode_id"] for t in selected}
            or any(t.get("priority_rank") is not None for t in registry["trends"]
                   if t.get("in_new_position_priority") is not True)):
        raise ValueError("priority_score_scope_mismatch")
    if observations is not None:
        for theme in selected:
            score = scores[theme["episode_id"]]
            if (not isinstance(score, dict) or not isinstance(score.get("factors"), dict)
                    or not all(trend_health.finite(score.get(k)) for k in ("base", "health_penalty", "total"))
                    or score != _score(score["factors"], observations[theme["trend_name"]])):
                raise ValueError("priority_score_mismatch")
