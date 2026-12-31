"""Compute one close's trend health from unique confirmed SW3 episodes and completed observations.
No publication, industry selection or trade decisions.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from datetime import date
from pathlib import Path
if __package__:
    from .industry_lifecycle import industry_route_confirmed, industry_tracking_active
else:
    from industry_lifecycle import industry_route_confirmed, industry_tracking_active

SCHEMA = "trend_health_v1"
HISTORY_DAYS = 4
OBSERVATION_DAYS = 5
LABELS = {0: "正常/未触发", 1: "放缓", 2: "衰减", 3: "高风险"}
PROTECTION_RANK = {"持有": 0, "警戒": 1, "防御": 2, "退出": 3}


def protection_decision(health_rank, curr):
    """Research-only protection state. Never a personal sell order or a formal Gate."""
    # EXIT requires independent price, relative-strength and breadth weakness;
    # a single severe day or high-risk health rank is insufficient.
    broken = (curr["m3"] < 0 and curr["m5"] < 0
              and curr["r"] < 0 and curr["b3"] <= 0.35
              and curr["b1"] <= 0.25)
    if broken:
        return "退出", "RED", "3/5日核心结构同时转负、弱于市场且广度明显收缩；优先核查既定持仓退出条件"
    if health_rank >= 2 or (curr["m3"] < 0 and curr["r"] <= 0 and curr["b1"] <= 0.25):
        return "防御", "ORANGE", "多维衰减或结构与广度同步走弱；暂停追高并复核保护位"
    if health_rank >= 1 or (curr["r"] < 0 and curr["b1"] <= 0.25):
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


def industry_id(row):
    return row["industry_lifecycle"]["episodes"][0]["episode_id"]


def confirmed_industries(registry):
    """Cross-theme benefit links share a single market observation."""
    seen = {}
    for theme in registry["trends"]:
        for row in theme["industry_assessments"]:
            if industry_route_confirmed(row):
                seen.setdefault(row["industry_code"], row)
    return list(seen.values())


def health_one(row, snapshots, required_dates=None, *, small_sample=None):
    code = row["industry_code"]
    base = {"episode_id": industry_id(row), "industry_code": code,
            "industry_name": row["industry_name"],
            "role": "NON_BINDING_RESEARCH", "market_invalidation": False,
            "new_position_eligibility_changed": False,
            "protection_status": "待评估", "protection_color": "GRAY",
            "protection_is_trade_instruction": False}
    if small_sample is not None:
        return {**base, "health": "未评估", "status": "INCOMPLETE_INDUSTRY_COVERAGE",
                "reason": f"当日行业样本较小（{small_sample}家），暂不评估健康度和保护状态。"}
    if len(snapshots) < 4:
        return {**base, "health": "待积累", "status": "INSUFFICIENT_HISTORY",
                "reason": "需要最近4个有效交易日的同口径数据；不得用最新一天重复填充历史。"}
    if required_dates is not None and (len(required_dates) != 4 or
            [s["trade_date"] for s in snapshots[-4:]] != list(required_dates)):
        return {**base, "health": "待积累", "status": "INSUFFICIENT_HISTORY",
                "reason": "最近4个实际交易日的同口径历史不连续或缺失。"}
    four = [s["industries"].get(code) for s in snapshots[-4:]]
    if any(v is None for v in four):
        return {**base, "health": "未评估", "status": "INCOMPLETE_INDUSTRY_COVERAGE",
                "reason": "本行业在4日窗口内缺少有效客观数据。"}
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
    small = {s["id"].removeprefix("industry:"): s["member_count"] for s in sector["sectors"]
             if s.get("kind") == "industry" and s.get("sample_quality") in {"SMALL_SAMPLE", "LOW_SAMPLE"}
             and s.get("member_count") == s.get("usable_count") and s.get("member_count")}
    observations = [health_one(row, history, required_dates, small_sample=small.get(row["industry_code"]))
                    for row in confirmed_industries(registry)]
    return observation_file(registry, previous, history, observations)


def comparison_history(health):
    """Ranks outside the full daily window, keyed by industry episode."""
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
    # Previously published theme ranks are never industry observations.
    if previous.get("scope") != "SW3":
        previous = {}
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
    for theme in registry["trends"]:
        for row in theme["industry_assessments"]:
            episode = industry_id(row)
            prior = prev_by_episode.get(episode)
            if (prior and industry_tracking_active(row) and prior["trade_date"] < daily[0]["trade_date"]
                    and prior["health_rank"] is not None and prior["protection_rank"] is not None):
                saved[episode] = prior
    return {
        "schema_version": SCHEMA, "scope": "SW3", "trade_date": day,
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


def prepare(registry, sector_path, previous_path, *, previous_day=None, previous_registry_version=3):
    """Use the same in-memory audit as migration and ranking, or read a standalone file."""
    day = registry["trade_date"]
    previous = read_history(previous_path, day, previous_day)
    # Only the first close after a v2 ledger can discard theme observations.
    if previous_registry_version != 2 and previous.get("scope") != "SW3":
        raise ValueError("INVALID_PREVIOUS_HEALTH_SCOPE")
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
        for industry in confirmed_industries(registry):
            row = health_one(industry, [])
            if row["status"] == "INSUFFICIENT_HISTORY":
                row.update(status="TREND_HEALTH_UNAVAILABLE", health="未评估",
                           reason="当日行业行情缺失、日期不符或指标无法核验。")
            rows.append(row)
        return observation_file(registry, previous, history, rows)
    # Reuse already frozen sessions. Only try to recover gaps from earlier commits.
    available = {x["trade_date"] for x in previous.get("sector_history", [])}
    recovered = None
    missing = set(required[:-1]) - available
    if missing:
        try:
            recovered = recover_history(day, missing)
        except (OSError, subprocess.CalledProcessError) as exc:
            print("TREND_HEALTH_HISTORY_GAP", type(exc).__name__, file=sys.stderr)
    return build(registry, sector, previous, recovered, require_sessions=True)


def handoff_observation(industry, health):
    code = industry["industry_code"]
    rows = [x for x in health["latest"] if x["industry_code"] == code]
    if (health.get("scope") != "SW3" or len(rows) != 1
            or rows[0]["industry_name"] != industry["industry_name"]
            or rows[0].get("role") != "NON_BINDING_RESEARCH" or any(
                rows[0].get(k) is not False for k in ("market_invalidation",
                "new_position_eligibility_changed", "protection_is_trade_instruction"))):
        raise ValueError("HEALTH_INDUSTRY_MISMATCH")
    row = rows[0]
    if row["status"] == "ASSESSED" and (
            LABELS.get(row.get("health_rank")) != row["health"]
            or PROTECTION_RANK.get(row["protection_status"]) != row.get("protection_rank")):
        raise ValueError("HEALTH_LABEL_RANK_MISMATCH")
    item = {key: row[key] for key in ("episode_id", "industry_code", "status", "health",
            "protection_status", "protection_change_vs_previous_observation")}
    item["reason"] = row["protection_reason"] if row["status"] == "ASSESSED" else row["reason"]
    validate_observation(industry, item)
    return item


def validate_observation(industry, item):
    if (not isinstance(item, dict) or item.get("episode_id") != industry_id(industry)
            or item.get("industry_code") != industry["industry_code"]
            or not isinstance(item.get("reason"), str) or not item["reason"].strip()):
        raise ValueError("HEALTH_OBSERVATION_IDENTITY")
    status = item.get("status")
    change = item.get("protection_change_vs_previous_observation")
    if status == "ASSESSED":
        if (item.get("health") not in LABELS.values() or item.get("protection_status") not in PROTECTION_RANK
                or change not in ("IMPROVED", "UNCHANGED", "WORSENED", "NOT_COMPARABLE")):
            raise ValueError("INVALID_ASSESSED_HEALTH")
        return
    if (status not in ("INSUFFICIENT_HISTORY", "INCOMPLETE_INDUSTRY_COVERAGE", "TREND_HEALTH_UNAVAILABLE")
            or item.get("protection_status") != "待评估" or change != "NOT_COMPARABLE"
            or item.get("health") != ("待积累" if status == "INSUFFICIENT_HISTORY" else "未评估")):
        raise ValueError("INVALID_PENDING_HEALTH")
