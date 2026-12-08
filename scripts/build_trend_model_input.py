"""Read-only, lossless model view of objective sector data; no ranking or state decisions."""
import argparse
import hashlib
import json
from pathlib import Path

HOLDOUT_ROW = {"score", "channels", "reason", "overlaps_with"}
HOLDOUT_META = {"review_capacity", "eligible_count", "selected_count", "deferred_count",
                "overlap_deduplicated_count", "discovery_coverage_audit"}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def pack(rows):
    """Lossless column encoding; heterogeneous key sets retain raw records."""
    if not rows:
        return {"raw": []}
    keys = list(rows[0])
    if any(set(row) != set(keys) for row in rows):
        return {"raw": rows}
    # Use canonical JSON comparison (null, bool and number are distinct).
    constants = {k: rows[0][k] for k in keys
                 if all(compact(row[k]) == compact(rows[0][k]) for row in rows)}
    cols = [k for k in keys if k not in constants]
    return {"constants": constants, "columns": cols,
            "rows": [[row[k] for k in cols] for row in rows]}


def unpack(table):
    if "raw" in table:
        return table["raw"]
    return [dict(table["constants"], **dict(zip(table["columns"], row)))
            for row in table["rows"]]


def market_view(audit):
    """All industries and every objective observation; no program shortlist before freeze."""
    sectors = audit["sectors"]
    if len(sectors) != audit["industry_count"] or len({r["id"] for r in sectors}) != len(sectors):
        raise ValueError("INCOMPLETE_INDUSTRY_COVERAGE")
    if any("daily_structure" not in r for r in sectors):
        raise ValueError("DAILY_STRUCTURE_UNAVAILABLE")
    base, observations = [], []
    for row in sorted(sectors, key=lambda r: r["id"]):
        ds = row["daily_structure"]
        b = {k: v for k, v in row.items() if k not in HOLDOUT_ROW | {"daily_structure"}}
        b["daily_structure_metadata"] = {k: v for k, v in ds.items() if k != "series"}
        base.append(b)
        observations.extend(dict(industry_id=row["id"], **day) for day in ds["series"])
    return {"metadata": {k: v for k, v in audit.items() if k not in HOLDOUT_META | {"sectors"}},
            "industries": pack(base), "daily_observations": pack(observations)}


def restore_objective(view):
    by_industry = {}
    for record in unpack(view["daily_observations"]):
        day = dict(record)
        code = day.pop("industry_id")
        by_industry.setdefault(code, []).append(day)
    rows = []
    for base in unpack(view["industries"]):
        row = dict(base)
        ds = dict(row.pop("daily_structure_metadata"))
        ds["series"] = by_industry.get(row["id"], [])
        row["daily_structure"] = ds
        rows.append(row)
    return dict(view["metadata"], sectors=rows)


def expected_objective(audit):
    return dict({k: v for k, v in audit.items() if k not in HOLDOUT_META | {"sectors"}},
                sectors=[{k: v for k, v in row.items() if k not in HOLDOUT_ROW}
                         for row in sorted(audit["sectors"], key=lambda r: r["id"])])


def write_model_input(audit_path, output_path, chunk_size=25):
    """One bounded JSON record per line; retain the unchanged raw audit for all gates."""
    raw = Path(audit_path).read_bytes()
    audit = json.loads(raw)
    expected = expected_objective(audit)
    if not expected["sectors"] or len(expected["sectors"]) != audit["industry_count"]:
        raise ValueError("INCOMPLETE_INDUSTRY_COVERAGE")
    if len({r["id"] for r in expected["sectors"]}) != audit["industry_count"]:
        raise ValueError("DUPLICATE_INDUSTRY")
    source_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    parts, restored = [], []
    observations = 0
    for i in range(0, len(audit["sectors"]), chunk_size):
        group = sorted(audit["sectors"], key=lambda r: r["id"])[i:i+chunk_size]
        view = market_view(dict(audit, sectors=group, industry_count=len(group)))
        part = {k: view[k] for k in ("industries", "daily_observations")}
        recovered = restore_objective(dict(part, metadata={}))["sectors"]
        restored.extend(recovered)
        observations += len(unpack(part["daily_observations"]))
        parts.append({"part": len(parts)+1, **part})
    if canonical(restored) != canonical(expected["sectors"]):
        raise ValueError("OBJECTIVE_ROUNDTRIP_MISMATCH")
    header = {
        "trade_date": audit["trade_date"],
        "source_blob": source_blob,
        "industry_count": audit["industry_count"],
        "daily_observation_count": observations,
        "part_count": len(parts),
        "metadata": {k:v for k,v in expected.items() if k != "sectors"},
    }
    records = [compact(header), *(compact(part) for part in parts)]
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    try:
        tmp.write_text("\n".join(records) + "\n", encoding="utf-8")
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return header


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", default="data/research/sector_discovery_audit.json")
    parser.add_argument("--output", default="data/research/sector_discovery_model_input.jsonl")
    args = parser.parse_args()
    header = write_model_input(args.audit, args.output)
    print(compact({k: v for k, v in header.items() if k != "metadata"}))


if __name__ == "__main__":
    main()
