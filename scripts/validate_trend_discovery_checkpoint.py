#!/usr/bin/env python3
"""Validate a stage-one discovery checkpoint structurally, not cognitively.

Only an external checkpoint submitted and read back before historical inputs
are exposed can corroborate timing. This script is NEVER proof of independence.
"""
import argparse
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from scripts.industry_lifecycle import SOURCE
except ModuleNotFoundError:
    from industry_lifecycle import SOURCE

BEIJING = timezone(timedelta(hours=8))
MARKET_INPUTS = ("data/research/sector_discovery_model_input.jsonl",
                 "data/research/sector_discovery_audit.json")

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BLOCKED_INPUTS = (
    "research/trend_registry.json", "research/trend_handoff.json", "research/trend_health.json",
    "active_industry_input.json", "research/trend_buy_",
    "data/research/sector_discovery_snapshot.json",
    "data/research/theme_evidence_snapshot.json")


def validate(checkpoint):
    issues = []
    if checkpoint.get("schema_version") != 1 or checkpoint.get("result_kind") != "a_share_firstpass_checkpoint":
        issues.append("checkpoint_schema_invalid")
    day = checkpoint.get("trade_date")
    if not isinstance(day, str) or not DAY.fullmatch(day):
        issues.append("checkpoint_date_invalid")
    if checkpoint.get("phase") != "PRE_HISTORY_PRE_PYTHON":
        issues.append("checkpoint_phase_invalid")
    if not isinstance(checkpoint.get("data_cutoff"), str) or not checkpoint["data_cutoff"].strip():
        issues.append("data_cutoff_missing")
    if checkpoint.get("read_previous_registry") is not False or checkpoint.get("read_python_candidates") is not False:
        issues.append("isolation_claim_not_explicit")
    for field in ("market_coverage", "industry_fact_coverage"):
        value = checkpoint.get(field)
        if not isinstance(value, dict) or not _text(value.get("scope")) or not isinstance(value.get("gaps"), list):
            issues.append(field + "_not_audited")
    inputs = checkpoint.get("inputs")
    if not isinstance(inputs, list) or not inputs:
        issues.append("inputs_missing")
    else:
        for item in inputs:
            if not isinstance(item, dict) or not _text(item.get("source")):
                issues.append("invalid_input")
                continue
            if any(x in item["source"] for x in BLOCKED_INPUTS):
                issues.append("biased_input_in_firstpass")
    candidates = checkpoint.get("candidates")
    if not isinstance(candidates, list):
        return issues + ["candidates_not_list"]
    seen = set()
    for item in candidates:
        if not isinstance(item, dict) or not _text(item.get("direction")):
            issues.append("invalid_candidate")
            continue
        name = item["direction"].strip()
        if name in seen:
            issues.append("duplicate_candidate")
        seen.add(name)
        if not isinstance(item.get("evidence"), list) or not item["evidence"]:
            issues.append("candidate_without_evidence")
    return issues


def _time(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("timezone_required")
    return moment.astimezone(BEIJING)


def _market_file(checkpoint):
    matches = [entry["source"] for entry in checkpoint["inputs"]
               if entry["source"] in MARKET_INPUTS]
    if len(matches) != 1:
        raise ValueError("one_discovery_market_input_required")
    return matches[0]


def _digest(scan):
    payload = [scan[key] for key in ("independent_discovery", "independent_discovery_frozen_at",
                                     "source_latest_blob_sha")]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def freeze(checkpoint, started_at, source_sha, frozen_at):
    """The caller supplies the real execution clock. This receipt stays with the close."""
    scan = {"independent_discovery": dict(checkpoint, started_at=started_at),
            "independent_discovery_count": len(checkpoint["candidates"]),
            "independent_discovery_frozen_at": frozen_at,
            "source_latest_blob_sha": source_sha}
    scan["independent_discovery_sha256"] = _digest(scan)
    _verify_freeze(scan, checkpoint["trade_date"], frozen_at)
    return scan


def _verify_freeze(scan, day, generated_at):
    checkpoint = scan.get("independent_discovery")
    if not isinstance(checkpoint, dict):
        raise ValueError("independent_discovery_missing")
    issues = validate(checkpoint)
    if issues:
        raise ValueError(",".join(issues))
    _market_file(checkpoint)
    for item in checkpoint["candidates"]:
        if not _text(item.get("counter_or_gap")) or not all(_cited(e) for e in item["evidence"]):
            raise ValueError("discovery_evidence_or_counter_missing")
        if any(path in e["source"] for e in item["evidence"] for path in BLOCKED_INPUTS):
            raise ValueError("biased_input_in_firstpass")
    started, frozen = _time(checkpoint["started_at"]), _time(scan["independent_discovery_frozen_at"])
    cutoff = _time(checkpoint["data_cutoff"])
    generated = _time(generated_at)
    if (checkpoint["trade_date"] != day or started.date().isoformat() != day
            or generated.date().isoformat() != day or not started <= frozen <= generated
            or cutoff.date().isoformat() != day or cutoff > min(frozen, _time(day + "T18:30:00+08:00"))
            or frozen > datetime.now(BEIJING)):
        raise ValueError("discovery_time_inconsistent")
    count = scan.get("independent_discovery_count")
    if type(count) is not int or count != len(checkpoint["candidates"]):
        raise ValueError("discovery_count_mismatch")
    if (not re.fullmatch(r"[0-9a-f]{40}", scan["source_latest_blob_sha"])
            or scan.get("independent_discovery_sha256") != _digest(scan)):
        raise ValueError("discovery_receipt_mismatch")
    return {item["direction"] for item in checkpoint["candidates"]}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _cited(item):
    return (isinstance(item, dict) and _text(item.get("finding"))
            and _text(item.get("source")) and SOURCE.fullmatch(item["source"]))


def _sw3(value):
    return isinstance(value, str) and re.fullmatch(r"S\d{6}", value) is not None


def _check_disposition(row, day):
    fields = ("candidate_name", "origin", "decision", "market_assessment",
              "industry_assessment", "decisive_reason", "recheck_trigger")
    if not isinstance(row, dict) or not all(_text(row.get(k)) for k in fields):
        raise ValueError("incomplete_candidate_disposition")
    name = row["candidate_name"]
    codes = row.get("covered_industries")
    if not isinstance(codes, list) or not all(map(_sw3, codes)):
        raise ValueError(name + ":invalid_covered_industries")
    assessments = {re.sub(r"[\W_]", "", row[k]) for k in fields[3:6]}
    if len(assessments) != 3 or "" in assessments:
        raise ValueError(name + ":duplicated_disposition_reasons")
    evidence = row.get("supporting_evidence")
    if not isinstance(evidence, list) or not evidence or not all(map(_cited, evidence)):
        raise ValueError(name + ":disposition_evidence_missing")
    status = row.get("industry_evidence_status")
    if status == "VERIFIED":
        industry = [e for e in evidence if e.get("kind") == "INDUSTRY"]
        if not industry or any(not e.get("available_at") or _time(e["available_at"]) > _time(day + "T18:30:00+08:00")
                               for e in industry):
            raise ValueError(name + ":industry_source_or_time_missing")
    elif status not in ("UNVERIFIED", "INCOMPLETE") or not _text(row.get("missing_evidence")):
        raise ValueError(name + ":industry_review_gap_missing")
    elif status == "INCOMPLETE" and row["decision"] != "INCOMPLETE":
        raise ValueError(name + ":unfinished_review_mislabeled")


def _check_assisted(snapshot, registry, rows):
    """When usable, match the assisted research scope without changing admission."""
    if (not isinstance(snapshot, dict) or snapshot.get("trade_date") != registry["trade_date"]
            or snapshot.get("status") != "COMPLETE" or snapshot.get("auxiliary_only") is not True
            or snapshot.get("point_in_time_eligible") is not True):
        return
    codes = {code for t in registry["trends"] for code in t.get("industry_codes", [])}
    for row in rows:
        codes.update(row["covered_industries"])
    # A broken optional entry cannot veto a close or hide another valid lead.
    def entries(field):
        items = snapshot.get(field)
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    hints = {h["industry_code"] for h in entries("sw3_independent_review_hints")
             if _sw3(h.get("industry_code"))}
    names = {row["candidate_name"] for row in rows} | {t["trend_name"] for t in registry["trends"]}
    missing = hints - codes
    for lead in entries("crosscheck_shortlist"):
        industries = lead.get("industry_codes")
        if not _text(lead.get("name")) or not isinstance(industries, list) or not industries or not all(map(_sw3, industries)):
            continue
        if lead["name"] not in names and codes.isdisjoint(industries):
            missing.add(lead["name"])
    if missing:
        raise ValueError("unaccounted_assisted_research:" + ",".join(sorted(missing)))


def validate_close(registry, *, market_path=None, snapshot=None):
    """Validate new research only. Reading the previous publication never reruns discovery."""
    scan = registry["scan_audit"]
    try:
        revisions = scan.get("same_day_revisions") or []
        generated = revisions[0]["previous_generated_at"] if revisions else registry["generated_at"]
        directions = _verify_freeze(scan, registry["trade_date"], generated)
        if market_path and _market_file(scan["independent_discovery"]) != market_path:
            raise ValueError("discovery_market_input_mismatch")
        covered = {t["trend_name"] for t in registry["trends"]}
        rows = scan.get("candidate_disposition_audit")
        if not isinstance(rows, list):
            raise ValueError("candidate_disposition_audit_missing")
        for row in rows:
            _check_disposition(row, registry["trade_date"])
            covered.add(row["candidate_name"])
            merged = row.get("discovery_directions", [])
            if not isinstance(merged, list) or not all(_text(d) and d in directions for d in merged):
                raise ValueError("unknown_merged_discovery")
            covered.update(merged)
        if directions - covered:
            raise ValueError("unaccounted_discovery:" + ",".join(sorted(directions - covered)))
        _check_assisted(snapshot, registry, rows)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        return ["discovery_audit:" + str(exc)]
    return []


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--started-at", help="Timestamp captured before researching the current close")
    p.add_argument("--freeze-output", type=Path, help="Create one immutable set of scan_audit fields")
    args = p.parse_args()
    try:
        doc = json.loads(Path(args.checkpoint).read_text(encoding="utf-8"))
        issues = validate(doc)
        if not issues and args.freeze_output:
            path = Path(_market_file(doc))
            raw = path.read_bytes()
            if json.loads(raw.partition(b"\n")[0] if path.suffix == ".jsonl" else raw)["trade_date"] != doc["trade_date"]:
                raise ValueError("discovery_source_date_mismatch")
            sha = hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()
            receipt = freeze(doc, args.started_at, sha, datetime.now(BEIJING).isoformat())
            with args.freeze_output.open("x", encoding="utf-8") as output:
                json.dump(receipt, output, ensure_ascii=False, indent=2)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError) as exc:
        issues = ["input_error:" + str(exc)]
    print(json.dumps({"status": "PASS" if not issues else "BLOCKED",
                      "validates_order_independently": False,
                      "errors": issues}, ensure_ascii=False))
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
