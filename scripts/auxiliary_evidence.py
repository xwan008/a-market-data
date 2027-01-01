"""Shared checks for daily SW3 data. Only crosscheck_shortlist can propose industries."""
from datetime import date
import json
from pathlib import Path
import re

SNAPSHOT_VERSION = 3
SW3_CROSSCHECK_LIMIT = 20
MIN_OWN_SCORE = 65.0
SCAN_SCOPE = "MAPPED_SW_LEVEL3_ONLY"
SHORTLIST_FIELDS = {
    "schema_version", "result_kind", "trade_date", "generated_at", "status",
    "no_trade_signal", "auxiliary_only", "decision_authority", "catalog_version",
    "catalog_as_of_date", "mapping_semantics", "candidate_types",
    "point_in_time_eligible", "scan_summary", "crosscheck_shortlist",
}
LEAD_FIELDS = {
    "industry_code", "industry_name", "rank", "route", "score", "own_score",
    "cooling_penalty", "peer_count", "agreeing_peer_count", "peer_bonus",
    "automatic_trend_admission",
}


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def audit_industries(audit, day):
    """Identify the objective universe independently of both optional snapshots."""
    if not (isinstance(audit, dict) and _date(day) and audit.get("trade_date") == day
            and audit.get("schema_version") == 1 and audit.get("scan_scope") == SCAN_SCOPE
            and type(audit.get("industry_count")) is int and audit["industry_count"] > 0
            and isinstance(audit.get("sectors"), list)
            and len(audit["sectors"]) == audit["industry_count"]):
        return {}
    names = {}
    for row in audit["sectors"]:
        if not isinstance(row, dict):
            return {}
        key, name = row.get("id"), row.get("name")
        if not (isinstance(key, str) and re.fullmatch(r"industry:S[0-9]{6}", key)
                and isinstance(name, str) and name.strip()):
            return {}
        code = key.split(":")[1]
        if code in names:
            return {}
        names[code] = name
    return names


def _between(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def valid_shortlist(snapshot, day, names):
    """Validate the dated ranked list against the scan, without reranking it."""
    if not (names and _date(day) and isinstance(snapshot, dict) and set(snapshot) == SHORTLIST_FIELDS
            and snapshot["schema_version"] == SNAPSHOT_VERSION
            and snapshot["result_kind"] == "a_share_theme_evidence_snapshot"
            and snapshot["status"] == "COMPLETE" and snapshot["trade_date"] == day
            and _date(snapshot["catalog_as_of_date"]) and snapshot["catalog_as_of_date"] <= day
            and snapshot["point_in_time_eligible"] is True
            and snapshot["no_trade_signal"] is True and snapshot["auxiliary_only"] is True
            and snapshot["candidate_types"] == ["SW_L3"]
            and snapshot["decision_authority"] == "independent_model_research_only"):
        return False
    scan, rows = snapshot["scan_summary"], snapshot["crosscheck_shortlist"]
    if not isinstance(scan, dict) or not isinstance(rows, list):
        return False
    dates = scan.get("signal_dates")
    if not (isinstance(dates, list) and dates and all(_date(d) for d in dates)
            and dates == sorted(set(dates)) and dates[-1] == day
            and not any(isinstance(v, (list, dict)) for k, v in scan.items() if k != "signal_dates")):
        return False
    limit, qualified = scan.get("crosscheck_limit"), scan.get("qualified_before_limit")
    if not (type(limit) is int and 1 <= limit <= SW3_CROSSCHECK_LIMIT
            and type(qualified) is int and 0 <= qualified <= len(names)
            and scan.get("industry_universe_count") == len(names)
            and scan.get("sector_audit_status") == "MATCHED"
            and scan.get("min_own_score") == MIN_OWN_SCORE
            and type(scan.get("crosscheck_shortlist_count")) is int
            and scan["crosscheck_shortlist_count"] == len(rows) == min(qualified, limit)):
        return False
    seen = set()
    previous = 105  # 100 points plus the maximum peer bonus.
    for rank, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != LEAD_FIELDS:
            return False
        code = row["industry_code"]
        if not (isinstance(code, str) and code in names and code not in seen
                and names[code] == row["industry_name"]
                and type(row["rank"]) is int and row["rank"] == rank
                and row["route"] in ("LAUNCH", "CONTINUATION")
                and row["automatic_trend_admission"] is False
                and type(row["peer_count"]) is int and type(row["agreeing_peer_count"]) is int
                and 0 <= row["agreeing_peer_count"] <= row["peer_count"] < len(names)
                and _between(row["cooling_penalty"], 0, 100) and _between(row["peer_bonus"], 0, 5)
                and _between(row["own_score"], MIN_OWN_SCORE, 100)
                and _between(row["score"], MIN_OWN_SCORE, previous)
                # Each component and the total are rounded separately to four decimals.
                and abs(row["score"] - row["own_score"] - row["peer_bonus"]) <= .00011):
            return False
        seen.add(code)
        previous = row["score"]
    return True


def _summary_valid(summary, audit, day):
    if not isinstance(summary, dict) or not isinstance(audit, dict):
        return False
    coverage = summary.get("discovery_coverage_audit")
    meta = summary.get("scan_audit")
    return (summary.get("schema_version") == SNAPSHOT_VERSION
            and summary.get("result_kind") == "sector_discovery_snapshot"
            and summary.get("trade_date") == day and summary.get("status") == "COMPLETE"
            and summary.get("no_trade_signal") is True
            and isinstance(meta, dict) and meta.get("scan_scope") == SCAN_SCOPE
            and meta.get("industry_count") == audit.get("industry_count")
            and not any(isinstance(v, list) for v in summary.values())
            and isinstance(coverage, dict) and coverage == audit.get("discovery_coverage_audit")
            and coverage.get("trade_date") == day
            and {k for k, v in coverage.items() if isinstance(v, list)}
                == {"sw2_parent_reviews", "price_anchor_hints", "data_gaps"})


def check_daily(day, root=Path("data/research"), *, prune=False):
    """One check for fallback and publication. Only discard the failed artifact."""
    audit_path = root / "sector_discovery_audit.json"
    sector_path = root / "sector_discovery_snapshot.json"
    theme_path = root / "theme_evidence_snapshot.json"
    audit = _read(audit_path)
    names = audit_industries(audit, day)
    sector_ok = bool(names) and _summary_valid(_read(sector_path), audit, day)
    theme_ok = valid_shortlist(_read(theme_path), day, names)
    if prune:
        if not names:
            audit_path.unlink(missing_ok=True)
            (root / "sector_member_daily.jsonl").unlink(missing_ok=True)
        if not sector_ok:
            sector_path.unlink(missing_ok=True)
        if not theme_ok:
            theme_path.unlink(missing_ok=True)
    return {"sector_audit": bool(names), "sector_discovery": sector_ok, "theme_evidence": theme_ok}
