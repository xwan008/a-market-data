"""Read-only research prototype. No production writes, discovery or state decisions."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.render_trend_report import research_input, render_protection

HOLDOUT_ROW = {"score", "channels", "reason"}
HOLDOUT_META = {"review_capacity", "eligible_count", "selected_count", "deferred_count",
                "overlap_deduplicated_count", "discovery_coverage_audit"}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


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


def auxiliary_view(audit, snapshot):
    """Only after independent discovery freezes. Preserve every auxiliary input."""
    if snapshot["trade_date"] != audit["trade_date"]:
        raise ValueError("AUXILIARY_DATE_MISMATCH")
    return {"trade_date": audit["trade_date"], "snapshot": snapshot,
            "coverage": {k: v for k, v in audit.items() if k in HOLDOUT_META},
            "program_industry_hints": pack([
                dict(id=row["id"], **{k: v for k, v in row.items() if k in HOLDOUT_ROW})
                for row in audit["sectors"]])}


def continuity_view(registry, handoff):
    """Reuse canonical active filter; retain full evidence for active themes initially."""
    work = research_input(registry, handoff)
    active = {}
    for row in work["active_industries"]:
        active.setdefault(row["theme_episode_id"], set()).add(row["assessment"]["industry_code"])
    themes = []
    for theme in registry["trends"]:
        codes = active.get(theme["episode_id"])
        if not codes:
            continue
        # Keep all existing theme-level evidence, not just the latest headline.
        t = {k: v for k, v in theme.items() if k != "industry_assessments"}
        themes.append(t)
    # This is research context, NOT a registry. Historical references in retained
    # theme evidence are not an instruction to re-review an exited industry.
    return {"trade_date": work["trade_date"], "active_industries": work["active_industries"],
            "active_theme_context": themes}


def protection_view(registry, health, verified=False):
    """Verification belongs to the existing workflow; do not infer it from date alone."""
    return render_protection(registry, health, verified)


def git_read(ref, path):
    raw = subprocess.check_output(["git", "show", f"{ref}:{path}"], cwd=ROOT).decode("utf-8")
    sha = subprocess.check_output(["git", "rev-parse", f"{ref}:{path}"], cwd=ROOT).decode().strip()
    return json.loads(raw), len(raw), sha


def emit_view(ref, view, *, verified=False, industry_id=None):
    """Only read the source(s) needed for this phase; never print the full source."""
    if view in {"market", "industry"}:
        audit, _, sha = git_read(ref, "data/research/sector_discovery_audit.json")
        if view == "market":
            return {"source_blob": sha, "data": market_view(audit)}
        matches = [row for row in audit["sectors"] if row["id"] == industry_id]
        if len(matches) != 1:
            raise ValueError("INDUSTRY_NOT_FOUND_OR_AMBIGUOUS")
        return {"trade_date": audit["trade_date"], "source_blob": sha,
                "data": {k: v for k, v in matches[0].items() if k not in HOLDOUT_ROW}}
    if view == "auxiliary":
        audit, _, sha = git_read(ref, "data/research/sector_discovery_audit.json")
        aux, _, aux_sha = git_read(ref, "data/research/theme_evidence_snapshot.json")
        return {"source_blobs": {"audit": sha, "aux": aux_sha},
                "data": auxiliary_view(audit, aux)}
    registry, _, sha = git_read(ref, "research/trend_registry.json")
    handoff, _, handoff_sha = git_read(ref, "research/trend_handoff.json")
    if view == "continuity":
        return {"source_blobs": {"registry": sha, "handoff": handoff_sha},
                "data": continuity_view(registry, handoff)}
    if view == "protection":
        research_input(registry, handoff)
        try:
            health, _, health_sha = git_read(ref, "research/trend_health.json")
        except subprocess.CalledProcessError:
            health, health_sha = None, None
        return {"source_blobs": {"registry": sha, "handoff": handoff_sha, "health": health_sha},
                "report": protection_view(registry, health, verified)}
    raise ValueError("UNKNOWN_VIEW")


def benchmark(ref):
    sources = {
        "audit": "data/research/sector_discovery_audit.json",
        "aux": "data/research/theme_evidence_snapshot.json",
        "registry": "research/trend_registry.json",
        "handoff": "research/trend_handoff.json",
    }
    loaded = {k: git_read(ref, p) for k, p in sources.items()}
    audit, aux, registry, handoff = [loaded[k][0] for k in sources]
    if len({x["trade_date"] for x in (audit, aux, registry, handoff)}) != 1:
        raise ValueError("FROZEN_INPUT_DATE_MISMATCH")
    view = market_view(audit)
    assert restore_objective(view) == expected_objective(audit)
    assert not (HOLDOUT_ROW & set(view["industries"].get("columns", [])))
    av = auxiliary_view(audit, aux)
    # Reassemble the original full audit, including deferred auxiliary fields.
    restored = restore_objective(view)
    restored.update(av["coverage"])
    by_code = {r["id"]: r for r in unpack(av["program_industry_hints"])}
    for row in restored["sectors"]:
        row.update(by_code[row["id"]])
    assert restored == dict(audit, sectors=sorted(audit["sectors"], key=lambda r: r["id"]))
    assert av["snapshot"] == aux
    cv = continuity_view(registry, handoff)
    assert cv["active_industries"] == research_input(registry, handoff)["active_industries"]
    assert {t["episode_id"] for t in cv["active_theme_context"]} == {r["theme_episode_id"] for r in cv["active_industries"]}
    assert all("industry_assessments" not in t for t in cv["active_theme_context"])
    raw_chars = sum(x[1] for x in loaded.values())
    view_chars = len(compact(view)) + len(compact(av)) + len(compact(cv))
    result = {"ref": ref, "date": audit["trade_date"],
              "source_blobs": {k: x[2] for k, x in loaded.items()},
              "industry_count": len(audit["sectors"]),
              "daily_observations": len(unpack(view["daily_observations"])),
              "active_industries": len(cv["active_industries"]),
              "market_raw_chars": loaded["audit"][1], "market_view_chars": len(compact(view)),
              "aux_view_chars": len(compact(av)), "continuity_view_chars": len(compact(cv)),
              "raw_chars_excluding_health": raw_chars, "view_chars_excluding_health": view_chars,
              "roundtrip_pass": True}
    # Some archived handoff commits precede auxiliary health publication.
    # Do not assert the health artifact is verified merely because it is same-date.
    try:
        health, hc, hs = git_read(ref, "research/trend_health.json")
    except subprocess.CalledProcessError:
        return result
    result.update(health_blob=hs, health_raw_chars=hc,
                  health_trade_date=health.get("trade_date"),
                  health_latest_chars=len(compact(health.get("latest"))),
                  health_unverified_report=protection_view(registry, health, False))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("refs", nargs="+", help="Frozen Git commit SHAs; read only")
    parser.add_argument("--view", choices=["market", "industry", "auxiliary", "continuity", "protection"])
    parser.add_argument("--industry-id", help="Exact industry:S... identifier for objective detail")
    parser.add_argument("--health-verified", action="store_true",
                        help="Caller has verified the exact source revision and workflow per protocol")
    args = parser.parse_args()
    if args.view:
        if len(args.refs) != 1:
            parser.error("a phase view requires one frozen Git ref")
        if args.view == "industry" and not args.industry_id:
            parser.error("--industry-id is required for industry detail")
        print(compact(emit_view(args.refs[0], args.view, verified=args.health_verified,
                                industry_id=args.industry_id)))
    else:
        for ref in args.refs:
            print(compact(benchmark(ref)))
