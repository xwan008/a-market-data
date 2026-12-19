"""Compute one close's trend health from locked themes and completed observations.
No publication, industry selection or trade decisions.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from datetime import date
from pathlib import Path
from statistics import median

SCHEMA = "trend_health_v1"
HISTORY_DAYS = 4
OBSERVATION_DAYS = 5
LABELS = {0: "正常/未触发", 1: "放缓", 2: "衰减", 3: "高风险"}
HEALTH_RANK = {label: rank for rank, label in LABELS.items()}
PROTECTION_RANK = {"持有": 0, "警戒": 1, "防御": 2, "退出": 3}


def minimum_protection_rank(health_rank):
    """Health alone can require up to 防御. Market evidence can raise it further."""
    return min(health_rank, PROTECTION_RANK["防御"])


def protection_decision(health_rank, curr):
    """Research-only protection state. Never a personal sell order or a formal Gate."""
    # EXIT requires independent price, relative-strength and breadth weakness;
    # a single severe day or high-risk health rank is insufficient.
    broken = (curr["m3"] < 0 and curr["m5"] < 0
              and curr["r"] < 0 and curr["b3"] <= 0.35
              and curr["b1"] <= 0.25)
    if broken:
        return "退出", "RED", "3/5日核心结构同时转负、弱于市场且广度明显收缩；优先核查既定持仓退出条件"
    floor = minimum_protection_rank(health_rank)
    if floor >= PROTECTION_RANK["防御"] or (curr["m3"] < 0 and curr["r"] <= 0 and curr["b1"] <= 0.25):
        return "防御", "ORANGE", "多维衰减或结构与广度同步走弱；暂停追高并复核保护位"
    if floor >= PROTECTION_RANK["警戒"] or (curr["r"] < 0 and curr["b1"] <= 0.25):
        return "警戒", "YELLOW", "已出现初步退潮信号；观察承接并检查原风险计划"
    return "持有", "GREEN", "当前未触发保护信号；仍须遵守原持仓风险计划"


def finite(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def valid_day(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def sector_metric(row):
    """Independent SW3 market observations; never infer industry fundamentals."""
    if row.get("kind") != "industry" or row.get("sample_quality") != "OK":
        return None
    ident = row.get("id", "")
    if not isinstance(ident, str) or not ident.startswith("industry:S"):
        return None
    if not finite(row.get("usable_count")) or row["usable_count"] < 3:
        return None
    fields = {
        "r": "relative_1d_vs_market_median_pct", "p": "median_1d_pct",
        "m3": "median_3d_pct", "m5": "median_5d_pct",
        "b3": "breadth_3d", "b5": "breadth_5d", "b1": "advance_ratio",
    }
    metric = {key: row.get(source) for key, source in fields.items()}
    if not all(finite(x) for x in metric.values()):
        return None
    if not all(0 <= metric[k] <= 1 for k in ("b1", "b3", "b5")):
        return None
    metric["n"] = row["usable_count"]
    return ident.removeprefix("industry:"), metric


def fresh_snapshot(sector):
    metrics = {}
    for row in sector.get("sectors", []):
        metric = sector_metric(row)
        if metric:
            metrics[metric[0]] = metric[1]
    return {"trade_date": sector["trade_date"], "market_return_median_pct": sector.get("market_median_return_1d_pct"), "industries": metrics}


def verified_snapshot(sector):
    if (sector.get("scan_scope") != "MAPPED_SW_LEVEL3_ONLY"
            or not finite(sector.get("market_median_return_1d_pct"))):
        raise ValueError("HEALTH_REFERENCE_UNAVAILABLE")
    snap = fresh_snapshot(sector)
    if not snap["industries"]:
        raise ValueError("HEALTH_METRICS_UNAVAILABLE")
    return snap


def aggregate(snapshot, codes):
    values = [snapshot["industries"].get(code) for code in codes]
    if not values or any(v is None for v in values):
        return None
    return {key: median(v[key] for v in values) for key in ("r", "p", "m3", "m5", "b3", "b5", "b1")}


def expected_sessions(sector):
    """Use the producer's dated market-session sequence, never calendar weekdays."""
    windows = set()
    for row in sector.get("sectors", []):
        series = (row.get("daily_structure") or {}).get("series") or []
        days = tuple(x.get("trade_date") for x in series)
        if days:
            if (not all(valid_day(d) for d in days) or tuple(sorted(set(days))) != days
                    or days[-1] != sector["trade_date"]):
                raise ValueError("INVALID_MARKET_SESSION_SEQUENCE")
            windows.add(days)
    if len(windows) > 1:
        raise ValueError("INCONSISTENT_MARKET_SESSION_SEQUENCE")
    return list(next(iter(windows))) if windows else []


AUDIT_PATH = "data/research/sector_discovery_audit.json"


def recover_history(day, missing):
    """Fill missing sessions only from matching frozen SW3 audit snapshots."""
    remaining = {d for d in missing if valid_day(d) and d < day}
    if not remaining:
        return []
    commits = subprocess.check_output(
        ["git", "log", "--first-parent", "--format=%H", "-n", "100", "HEAD", "--", AUDIT_PATH],
        text=True).splitlines()
    recovered = []
    for commit in commits:
        try:
            audit = json.loads(subprocess.check_output(
                ["git", "show", f"{commit}:{AUDIT_PATH}"], stderr=subprocess.PIPE))
            d = audit["trade_date"]
            if d not in remaining:
                continue
            # Only the latest frozen revision for each required date is eligible.
            remaining.remove(d)
            snap = verified_snapshot(audit)
            snap.update(source_mode="FROZEN_SECTOR_AUDIT", source_commit=commit)
            recovered.append(snap)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError) as exc:
            print("TREND_HEALTH_HISTORY_GAP", commit, type(exc).__name__, file=sys.stderr)
        if not remaining:
            break
    return sorted(recovered, key=lambda x: x["trade_date"])


def confirmed_core_codes(theme):
    confirmed = {x.get("industry_code") for x in theme.get("industry_assessments", [])
                 if x.get("market_state") == "趋势确认"}
    core = theme.get("confirmation_audit", {}).get("core_industry_codes") or theme.get("industry_codes") or []
    return sorted(set(core) & confirmed)


def health_one(theme, snapshots, required_dates=None):
    """At least 4 ordered as-of trading-day observations, same confirmed core set."""
    name = theme.get("trend_name") or theme.get("episode_id")
    base = {"episode_id": theme.get("episode_id"), "trend_name": name,
            "formal_market_state": theme.get("market_state"),
            "role": "NON_BINDING_RESEARCH", "market_invalidation": False,
            "new_position_eligibility_changed": False,
            "protection_status": "待评估", "protection_color": "GRAY",
            "protection_is_trade_instruction": False}
    if theme.get("trend_basis", "A_SHARE") != "A_SHARE":
        return {**base, "health": "未评估", "status": "COMMODITY_FIRST_ANCHOR",
                "reason": "商品第一锚需要自身多日价格和供需证据；A股扩散不得替代商品趋势健康度。"}
    codes = confirmed_core_codes(theme)
    base["confirmed_core_industry_codes"] = codes
    if not codes:
        return {**base, "health": "未评估", "status": "NO_CONFIRMED_CORE_SW3",
                "reason": "核心申万三级行业无独立确认样本。"}
    if len(snapshots) < 4:
        return {**base, "health": "待积累", "status": "INSUFFICIENT_HISTORY",
                "reason": "需要最近4个有效交易日的同口径数据；不得用最新一天重复填充历史。"}
    if required_dates is not None and (len(required_dates) != 4 or
            [s["trade_date"] for s in snapshots[-4:]] != list(required_dates)):
        return {**base, "health": "待积累", "status": "INSUFFICIENT_HISTORY",
                "reason": "最近4个实际交易日的同口径历史不连续或缺失。"}
    four = [aggregate(s, codes) for s in snapshots[-4:]]
    if any(v is None for v in four):
        return {**base, "health": "未评估", "status": "INCOMPLETE_CORE_COVERAGE",
                "reason": "至少一个已确认核心行业在4日窗口内缺少有效客观数据。"}
    old2, old1, prev, curr = four
    previous_relative = (old2["r"] + old1["r"]) / 2
    recent_relative = (prev["r"] + curr["r"]) / 2
    # Protection indicators do not control industry eligibility.
    rs_slow = (recent_relative <= 0.75 and previous_relative - recent_relative >= 1.5)
    momentum_slow = (curr["m3"] > 0 and prev["m3"] - curr["m3"] >= 2.0)
    breadth_narrow = (curr["b5"] >= 0.5 and curr["b3"] <= curr["b5"] - 0.25)
    signals = ["RELATIVE_STRENGTH_DECAY"] if rs_slow else []
    if momentum_slow:
        signals.append("MOMENTUM_DECAY")
    if breadth_narrow:
        signals.append("BREADTH_NARROWING")
    # Severe contraction is a warning, not proof of structural invalidation.
    severe_divergence = (curr["b1"] <= 0.25 and curr["r"] < 0
                         and prev["m3"] - curr["m3"] >= 2.0)
    if severe_divergence:
        signals.append("SEVERE_SAME_DAY_CONTRACTION")
    score = int(rs_slow) + int(momentum_slow) + int(breadth_narrow)
    rank = 3 if (score == 3 or severe_divergence) else min(score, 2)
    protection, color, protection_reason = protection_decision(rank, curr)
    return {**base, "health": LABELS[rank], "status": "ASSESSED",
            "protection_status": protection, "protection_color": color,
            "protection_rank": PROTECTION_RANK[protection],
            "protection_reason": protection_reason,
            "health_rank": rank, "signal_count": score, "signals": signals,
            "dimensions": {"relative_strength_decay": rs_slow,
                           "momentum_decay": momentum_slow,
                           "breadth_narrowing": breadth_narrow,
                           "severe_same_day_contraction": severe_divergence},
            "metrics": {"relative_recent_2d_pp": round(recent_relative, 4),
                        "relative_previous_2d_pp": round(previous_relative, 4),
                        "relative_today_pp": round(curr["r"], 4),
                        "median_3d_return_pct": round(curr["m3"], 4),
                        "previous_median_3d_return_pct": round(prev["m3"], 4),
                        "advance_ratio_today": round(curr["b1"], 4),
                        "breadth_3d": round(curr["b3"], 4),
                        "breadth_5d": round(curr["b5"], 4)},
            "reason": "独立3维量价健康度研究；高风险仍不等于正式失效，无法替代结构支撑和产业反证判断。"}


def build(registry, sector, previous=None, recovered=None, require_sessions=False):
    previous = previous or {}
    day = registry.get("trade_date")
    if not valid_day(day) or day != sector.get("trade_date"):
        raise ValueError("ASOF_DATE_MISMATCH")
    if registry.get("status") != "COMPLETE":
        raise ValueError("FORMAL_REGISTRY_NOT_COMPLETE")
    if not isinstance(sector.get("sectors"), list) or not sector["sectors"]:
        raise ValueError("SECTOR_AUDIT_UNAVAILABLE")
    if not finite(sector.get("market_median_return_1d_pct")):
        raise ValueError("MARKET_REFERENCE_UNAVAILABLE")
    if previous and previous.get("schema_version") != SCHEMA:
        raise ValueError("INCOMPATIBLE_PREVIOUS_HEALTH_FILE")
    history = [x for x in previous.get("sector_history", []) if x.get("trade_date") != day]
    if any(not valid_day(x.get("trade_date")) for x in history):
        raise ValueError("INVALID_HEALTH_HISTORY_DATE")
    if any(x["trade_date"] > day for x in history):
        raise ValueError("FUTURE_HISTORY_INPUT_FORBIDDEN")
    if recovered is not None:
        # Preserve frozen sessions and all recorded research decisions.
        by_date = {x["trade_date"]: x for x in history}
        for x in recovered:
            if not valid_day(x.get("trade_date")) or x["trade_date"] >= day:
                raise ValueError("INVALID_RECOVERED_HISTORY_DATE")
            by_date.setdefault(x["trade_date"], x)
        history = list(by_date.values())
    sessions = expected_sessions(sector)
    required_dates = sessions[-4:] if sessions or require_sessions else None
    snap = fresh_snapshot(sector)
    if not snap["industries"]:
        raise ValueError("NO_VALID_INDUSTRY_METRICS")
    history.append(snap)
    history.sort(key=lambda x: x["trade_date"])
    if len({x["trade_date"] for x in history}) != len(history):
        raise ValueError("DUPLICATE_HEALTH_HISTORY_DATE")
    history = history[-HISTORY_DAYS:]
    if not isinstance(registry.get("trends"), list):
        raise ValueError("REGISTRY_TRENDS_UNAVAILABLE")
    observations = []
    for t in registry["trends"]:
        if t.get("market_state") == "趋势确认":
            observations.append(health_one(t, history, required_dates))
    return observation_file(registry, previous, history, observations)


def comparison_history(health):
    """Ranks outside the full daily window, keyed by trend episode."""
    saved = health.get("comparison_by_episode", {})
    if not isinstance(saved, dict):
        raise ValueError("INVALID_HEALTH_COMPARISON")
    if not saved:
        return {}
    first_day = health["daily_observations"][0]["trade_date"]
    for episode, row in saved.items():
        if (not isinstance(episode, str) or not episode or not isinstance(row, dict)
                or set(row) != {"trade_date", "health_rank", "protection_rank"}
                or not valid_day(row["trade_date"]) or row["trade_date"] >= first_day
                or type(row["health_rank"]) is not int or row["health_rank"] not in LABELS
                or type(row["protection_rank"]) is not int or row["protection_rank"] not in PROTECTION_RANK.values()):
            raise ValueError("INVALID_HEALTH_COMPARISON")
    return saved.copy()


def observation_file(registry, previous, history, observations):
    day = registry["trade_date"]
    prev_observations = [x for x in previous.get("daily_observations", [])
                         if x["trade_date"] < day]
    prev_by_episode = comparison_history(previous)
    for o in prev_observations:
        for row in o.get("trends", []):
            # A pending observation supersedes an older assessment too.
            prev_by_episode[row["episode_id"]] = {
                "trade_date": o["trade_date"], "health_rank": row.get("health_rank"),
                "protection_rank": row.get("protection_rank")}
    for row in observations:
        prev = prev_by_episode.get(row["episode_id"])
        a, b = prev.get("health_rank") if prev else None, row.get("health_rank")
        row["change_vs_previous_observation"] = (
            "WORSENED" if a is not None and b is not None and b > a
            else "IMPROVED" if a is not None and b is not None and b < a
            else "UNCHANGED" if a is not None and b is not None else "NOT_COMPARABLE")
        c, d = prev.get("protection_rank") if prev else None, row.get("protection_rank")
        row["protection_change_vs_previous_observation"] = (
            "WORSENED" if c is not None and d is not None and d > c
            else "IMPROVED" if c is not None and d is not None and d < c
            else "UNCHANGED" if c is not None and d is not None else "NOT_COMPARABLE")
    daily = prev_observations[-(OBSERVATION_DAYS - 1):] + [{"trade_date": day, "trends": observations}]
    # A same-day revision must still see the last observation before today.
    # Pending ranks and a missing comparison both yield NOT_COMPARABLE.
    saved = {}
    for theme in registry.get("trends", []):
        episode = theme["episode_id"]
        prior = prev_by_episode.get(episode)
        if (theme.get("lifecycle_status") != "已失效" and prior
                and prior["trade_date"] < daily[0]["trade_date"]
                and prior["health_rank"] is not None and prior["protection_rank"] is not None):
            saved[episode] = prior
    return {
        "schema_version": SCHEMA, "trade_date": day,
        "status": "FORMAL_AUXILIARY_NON_BINDING",
        "input_sources": {"formal_registry": "research/trend_registry.json",
                          "sector_audit": "data/research/sector_discovery_audit.json"},
        "parameters": {"relative_recent_max_pp": 0.75, "relative_deterioration_min_pp": 1.5,
                       "momentum_drop_min_pp": 2.0, "breadth_gap_min": 0.25,
                       "required_sessions": 4, "parameter_status": "NOT_OUT_OF_SAMPLE_VALIDATED"},
        "latest": observations,
        "daily_observations": daily,
        "comparison_by_episode": saved,
        "sector_history": history[-HISTORY_DAYS:],
    }


def read_history(path, day, previous_day):
    """Require a complete published baseline, including when revising the same close."""
    try:
        previous = read(path)
    except (OSError, ValueError) as exc:
        raise ValueError("PREVIOUS_HEALTH_UNAVAILABLE") from exc
    if (not isinstance(previous, dict) or previous.get("schema_version") != SCHEMA
            or previous.get("status") != "FORMAL_AUXILIARY_NON_BINDING"
            or not valid_day(previous.get("trade_date")) or previous["trade_date"] > day
            or (previous_day is not None and previous["trade_date"] != previous_day)
            or not isinstance(previous.get("latest"), list)):
        raise ValueError("INVALID_PREVIOUS_HEALTH")
    for key, field, kind in (("daily_observations", "trends", list),
                             ("sector_history", "industries", dict)):
        records = previous.get(key)
        if not isinstance(records, list):
            raise ValueError("INVALID_PREVIOUS_HEALTH")
        last = ""
        for row in records:
            if (not isinstance(row, dict) or not valid_day(row.get("trade_date"))
                    or not last < row["trade_date"] <= previous["trade_date"]
                    or not isinstance(row.get(field), kind)):
                raise ValueError("INVALID_PREVIOUS_HEALTH")
            last = row["trade_date"]
    daily = previous["daily_observations"]
    if not daily or daily[-1] != {"trade_date": previous["trade_date"], "trends": previous["latest"]}:
        raise ValueError("INVALID_PREVIOUS_HEALTH")
    comparison_history(previous)
    return previous


def prepare(registry, sector_path, previous_path, *, previous_day=None):
    """Use the same in-memory audit as migration and ranking, or read a standalone file."""
    previous = read_history(previous_path, registry["trade_date"], previous_day)
    return _prepare(registry, sector_path, previous, recover_missing=True)


def _prepare(registry, sector_path, previous, *, recover_missing):
    day = registry["trade_date"]
    try:
        sector = sector_path if isinstance(sector_path, dict) else read(sector_path)
        if not isinstance(sector, dict) or sector.get("trade_date") != day:
            raise ValueError("HEALTH_DATE_MISMATCH")
        required = expected_sessions(sector)[-4:]
        verified_snapshot(sector)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        print("TREND_HEALTH_UNAVAILABLE", type(exc).__name__, file=sys.stderr)
        history = [x for x in previous.get("sector_history", []) if x["trade_date"] < day]
        rows = []
        for theme in registry["trends"]:
            if theme["market_state"] != "趋势确认":
                continue
            row = health_one(theme, [])
            if row["status"] == "INSUFFICIENT_HISTORY":
                row.update(status="TREND_HEALTH_UNAVAILABLE", health="未评估",
                           reason="当日行业行情缺失、日期不符或指标无法核验。")
            rows.append(row)
        return observation_file(registry, previous, history, rows)
    # Reuse already frozen sessions. Only try to recover gaps from earlier commits.
    available = {x["trade_date"] for x in previous.get("sector_history", [])}
    recovered = None
    missing = set(required[:-1]) - available
    if missing and recover_missing:
        try:
            recovered = recover_history(day, missing)
        except (OSError, subprocess.CalledProcessError) as exc:
            print("TREND_HEALTH_HISTORY_GAP", type(exc).__name__, file=sys.stderr)
    return build(registry, sector, previous, recovered, require_sessions=True)


def validate_latest(registry, health, sector=None):
    """Replay assessed themes, including unselected ones, without reading any new history."""
    day = registry["trade_date"]
    history = health.get("sector_history", [])
    dates = [snap["trade_date"] for snap in history]
    if (not all(valid_day(d) and d <= day for d in dates) or dates != sorted(set(dates))):
        raise ValueError("HEALTH_HISTORY_DATE_MISMATCH")
    if sector is not None:
        # A new close must reproduce the current snapshot from the bound source.
        # Same-day replacement excludes today's observation from change comparisons.
        rebuilt = _prepare(registry, sector, health, recover_missing=False)
        if rebuilt["sector_history"] != history:
            raise ValueError("HEALTH_MARKET_SNAPSHOT_MISMATCH")
        expected = rebuilt["latest"]
    else:
        # Readback has no independent session calendar. Never promote a pending
        # observation from four stored dates that might have a gap.
        themes = {t["episode_id"]: t for t in registry["trends"]}
        rows = []
        for row in health["latest"]:
            if row["status"] == "ASSESSED":
                if len(dates) < HISTORY_DAYS or dates[-1] != day:
                    raise ValueError("HEALTH_ASSESSED_HISTORY_MISSING")
                rows.append(health_one(themes[row["episode_id"]], history))
            else:
                if (row.get("health_rank") is not None or row.get("protection_rank") is not None
                        or row.get("protection_color") != "GRAY" or row.get("protection_reason")):
                    raise ValueError("INVALID_PENDING_HEALTH")
                rows.append(row.copy())
        expected = observation_file(registry, health, history, rows)["latest"]
    for actual, computed in zip(health["latest"], expected, strict=True):
        if (actual != computed or any(type(actual.get(key)) is not type(computed.get(key))
                                     for key in ("health_rank", "protection_rank"))):
            raise ValueError("HEALTH_OBSERVATION_MISMATCH:" + actual["episode_id"])


def handoff_observation(theme, health):
    """A theme observation has an explicit scope. Never apply it to other industries."""
    episode = theme["episode_id"]
    if theme["market_state"] != "趋势确认":
        return {"episode_id": episode, "confirmed_core_industry_codes": [],
                "status": "THEME_NOT_CONFIRMED", "health": "未评估",
                "protection_status": "待评估", "protection_change_vs_previous_observation": "NOT_COMPARABLE",
                "reason": "主题尚未确认，已确认的子行业单独比较。"}
    rows = [x for x in health["latest"] if x["episode_id"] == episode]
    if len(rows) != 1 or rows[0]["trend_name"] != theme["trend_name"]:
        raise ValueError("HEALTH_THEME_MISMATCH")
    row = rows[0]
    codes = confirmed_core_codes(theme) if theme.get("trend_basis", "A_SHARE") == "A_SHARE" else []
    if (row.get("confirmed_core_industry_codes", []) != codes
            or row.get("formal_market_state") != "趋势确认"
            or row.get("role") != "NON_BINDING_RESEARCH"
            or any(row.get(k) is not False for k in ("market_invalidation",
                   "new_position_eligibility_changed", "protection_is_trade_instruction"))):
        raise ValueError("HEALTH_SCOPE_MISMATCH")
    item = {k: row[k] for k in ("episode_id", "status", "health", "protection_status",
                                "protection_change_vs_previous_observation")}
    item["confirmed_core_industry_codes"] = codes
    item["reason"] = row.get("protection_reason") or row.get("reason")
    validate_observation(theme, item)
    return item


def validate_observation(theme, item):
    confirmed = theme["market_state"] == "趋势确认"
    stock_theme = theme.get("trend_basis", "A_SHARE") == "A_SHARE"
    codes = confirmed_core_codes(theme) if confirmed and stock_theme else []
    if (not isinstance(item, dict) or item.get("episode_id") != theme["episode_id"]
            or item.get("confirmed_core_industry_codes") != codes
            or not isinstance(item.get("reason"), str) or not item["reason"].strip()):
        raise ValueError("HEALTH_OBSERVATION_IDENTITY")
    status = item.get("status")
    change = item.get("protection_change_vs_previous_observation")
    if status == "ASSESSED":
        if (not codes or item.get("health") not in HEALTH_RANK
                or item.get("protection_status") not in PROTECTION_RANK
                or change not in ("IMPROVED", "UNCHANGED", "WORSENED", "NOT_COMPARABLE")):
            raise ValueError("INVALID_ASSESSED_HEALTH")
        if PROTECTION_RANK[item["protection_status"]] < minimum_protection_rank(HEALTH_RANK[item["health"]]):
            raise ValueError("HEALTH_PROTECTION_CONFLICT")
        return
    allowed = (("THEME_NOT_CONFIRMED",) if not confirmed else
               ("COMMODITY_FIRST_ANCHOR",) if not stock_theme else
               ("NO_CONFIRMED_CORE_SW3",) if not codes else
               ("INSUFFICIENT_HISTORY", "INCOMPLETE_CORE_COVERAGE", "TREND_HEALTH_UNAVAILABLE"))
    if (status not in allowed or item.get("protection_status") != "待评估"
            or item.get("health") != ("待积累" if status == "INSUFFICIENT_HISTORY" else "未评估")
            or change != "NOT_COMPARABLE"):
        raise ValueError("INVALID_PENDING_HEALTH")
