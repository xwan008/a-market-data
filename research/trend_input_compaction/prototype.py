"""Read-only research prototype. No production writes, discovery or state decisions."""
import argparse
from copy import deepcopy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.render_trend_report import research_input, render_protection
from scripts.trend_registry import validate as migration_gate
from scripts.validate_trend_publication_pair import validate as pair_gate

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


def diff_value(before, after):
    """Exact structural changes, preserving unchanged history and original array order."""
    if compact(before) == compact(after):
        return None
    if isinstance(before, dict) and isinstance(after, dict):
        added = {k: v for k, v in after.items() if k not in before}
        removed = [k for k in before if k not in after]
        changed = {k: d for k in after if k in before
                   for d in [diff_value(before[k], after[k])] if d is not None}
        return {"op": "object", "add": added, "remove": removed, "change": changed}
    if isinstance(before, list) and isinstance(after, list):
        if len(after) >= len(before) and compact(before) == compact(after[:len(before)]):
            return {"op": "append", "items": after[len(before):]}
        # Nested industry/episode records with identical identities can be edited
        # without resending their prior lifecycle evidence.
        if len(before) == len(after) and before and all(
            isinstance(a, dict) and isinstance(b, dict) and any(
                a.get(k) is not None and a.get(k) == b.get(k)
                for k in ("industry_code", "episode_id"))
            for a, b in zip(before, after)
        ):
            return {"op": "indexed", "change": {
                str(i): d for i, (a, b) in enumerate(zip(before, after))
                for d in [diff_value(a, b)] if d is not None}}
    return {"op": "replace", "value": after}


def apply_value(before, patch):
    if patch is None:
        return deepcopy(before)
    op = patch["op"]
    if op == "replace" and set(patch) == {"op", "value"}:
        return deepcopy(patch["value"])
    if op == "append" and set(patch) == {"op", "items"} and isinstance(before, list):
        if not isinstance(patch["items"], list):
            raise ValueError("INVALID_APPEND")
        return deepcopy(before + patch["items"])
    if op == "object" and set(patch) == {"op", "add", "remove", "change"} and isinstance(before, dict):
        add, remove, change = patch["add"], patch["remove"], patch["change"]
        if not isinstance(add, dict) or not isinstance(remove, list) or not isinstance(change, dict):
            raise ValueError("INVALID_OBJECT_PATCH")
        if (set(add) & set(before) or len(set(remove)) != len(remove)
                or not set(remove) <= set(before) or not set(change) <= set(before)
                or set(remove) & set(change)):
            raise ValueError("OBJECT_PATCH_CONFLICT")
        result = {k: apply_value(v, change.get(k)) for k, v in before.items() if k not in remove}
        result.update(deepcopy(add))
        return result
    if op == "indexed" and set(patch) == {"op", "change"} and isinstance(before, list):
        changes = patch["change"]
        if not isinstance(changes, dict) or not set(changes) <= {str(i) for i in range(len(before))}:
            raise ValueError("INDEXED_PATCH_CONFLICT")
        return [apply_value(v, changes.get(str(i))) for i, v in enumerate(before)]
    raise ValueError("INVALID_PATCH_OPERATION")


def by_episode(registry):
    rows = registry["trends"]
    result = {row["episode_id"]: row for row in rows}
    if len(result) != len(rows) or any(not isinstance(k, str) or not k for k in result):
        raise ValueError("DUPLICATE_OR_INVALID_EPISODE")
    return result


def build_delta(previous, proposed, handoff, previous_sha):
    """Replay encoder only. In actual use research supplies explicit changes."""
    if proposed["trade_date"] <= previous["trade_date"]:
        raise ValueError("ONLY_CROSS_DAY_CLOSE_SUPPORTED")
    old, new = by_episode(previous), by_episode(proposed)
    previous_history, current_history = previous["invalidated_history"], proposed["invalidated_history"]
    if current_history[:len(previous_history)] != previous_history:
        raise ValueError("EXIT_HISTORY_REWRITE_UNSUPPORTED")
    omitted = {"trends", "invalidated_history", "scan_audit"}
    old_header = {k: v for k, v in previous.items() if k not in omitted}
    new_header = {k: v for k, v in proposed.items() if k not in omitted}
    return {
        "previous_registry_blob_sha": previous_sha,
        "trade_date": proposed["trade_date"],
        "header_patch": diff_value(old_header, new_header),
        "theme_order": list(new),
        "existing_theme_patches": {k: d for k in new if k in old
                                   for d in [diff_value(old[k], new[k])] if d is not None},
        "new_themes": {k: v for k, v in new.items() if k not in old},
        "invalidated_history_append": current_history[len(previous_history):],
        # These are CURRENT-round research decisions, never inferred or carried forward.
        "scan_audit": proposed["scan_audit"],
        "handoff": handoff,
    }


def assemble_delta(previous, delta, previous_sha):
    """Materialize the full proposed pair in memory, without writing formal files."""
    required = {"previous_registry_blob_sha", "trade_date", "header_patch", "theme_order",
                "existing_theme_patches", "new_themes", "invalidated_history_append",
                "scan_audit", "handoff"}
    if not isinstance(delta, dict) or set(delta) != required:
        raise ValueError("DELTA_FIELDS_INVALID")
    if delta["previous_registry_blob_sha"] != previous_sha:
        raise ValueError("BASELINE_BLOB_MISMATCH")
    if delta["trade_date"] <= previous["trade_date"]:
        raise ValueError("ONLY_CROSS_DAY_CLOSE_SUPPORTED")
    old = by_episode(previous)
    order, changes, added = delta["theme_order"], delta["existing_theme_patches"], delta["new_themes"]
    if (not isinstance(order, list) or not isinstance(changes, dict) or not isinstance(added, dict)
            or len(set(order)) != len(order) or set(added) & set(old)
            or set(added) != set(order) - set(old)
            or not set(changes) <= set(order) & set(old)):
        raise ValueError("THEME_DELTA_MEMBERSHIP_CONFLICT")
    if not isinstance(delta["invalidated_history_append"], list):
        raise ValueError("INVALID_EXIT_HISTORY_APPEND")
    omitted = {"trends", "invalidated_history", "scan_audit"}
    header = apply_value({k: v for k, v in previous.items() if k not in omitted}, delta["header_patch"])
    if not isinstance(header, dict) or set(header) & omitted or header.get("trade_date") != delta["trade_date"]:
        raise ValueError("HEADER_DELTA_CONFLICT")
    themes = [apply_value(old[k], changes.get(k)) if k in old else deepcopy(added[k]) for k in order]
    if [t["episode_id"] for t in themes] != order:
        raise ValueError("THEME_IDENTITY_CHANGED")
    result = dict(header, trends=themes,
                  invalidated_history=deepcopy(previous["invalidated_history"] + delta["invalidated_history_append"]),
                  scan_audit=deepcopy(delta["scan_audit"]))
    return result, deepcopy(delta["handoff"])


def validate_delta(previous, previous_handoff, delta, previous_sha, audit, snapshot):
    errors = pair_gate(previous, previous_handoff)
    if errors:
        raise ValueError("BASELINE_PAIR_BLOCKED:" + compact(errors))
    proposed, handoff = assemble_delta(previous, delta, previous_sha)
    errors = migration_gate(previous, proposed, previous_sha, snapshot=snapshot, sector_audit=audit)
    errors += pair_gate(proposed, handoff)
    if errors:
        raise ValueError("EXISTING_GATES_BLOCKED:" + compact(errors))
    return proposed, handoff


def materialize_delta(previous_ref, current_input_ref, delta, output_dir):
    """Research-only proposal materialization. No production path or Git write."""
    previous, _, sha = git_read(previous_ref, "research/trend_registry.json")
    previous_handoff, _, handoff_sha = git_read(previous_ref, "research/trend_handoff.json")
    audit, _, audit_sha = git_read(current_input_ref, "data/research/sector_discovery_audit.json")
    snapshot, _, snapshot_sha = git_read(current_input_ref, "data/research/theme_evidence_snapshot.json")
    if delta.get("scan_audit", {}).get("source_latest_blob_sha") != audit_sha:
        raise ValueError("CURRENT_AUDIT_BLOB_MISMATCH")
    proposed, handoff = validate_delta(previous, previous_handoff, delta, sha, audit, snapshot)
    destination = Path(output_dir).resolve()
    if destination == ROOT or ROOT in destination.parents:
        raise ValueError("RESEARCH_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    destination.mkdir(exist_ok=False, parents=False)
    registry_path, handoff_path = destination / "trend_registry.json", destination / "trend_handoff.json"
    for path, value in ((registry_path, proposed), (handoff_path, handoff)):
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    assert json.loads(registry_path.read_text(encoding="utf-8")) == proposed
    assert json.loads(handoff_path.read_text(encoding="utf-8")) == handoff
    return {"status": "PASS", "trade_date": proposed["trade_date"],
            "source_blobs": {"previous_registry": sha, "previous_handoff": handoff_sha,
                             "audit": audit_sha, "snapshot": snapshot_sha},
            "proposed_registry_chars": len(registry_path.read_text(encoding="utf-8")),
            "proposed_handoff_chars": len(handoff_path.read_text(encoding="utf-8")),
            "output_dir": str(destination), "readback": "PASS", "production_write": False}


def replay_delta(previous_ref, current_ref):
    previous, _, previous_sha = git_read(previous_ref, "research/trend_registry.json")
    previous_handoff, _, _ = git_read(previous_ref, "research/trend_handoff.json")
    original, raw_chars, _ = git_read(current_ref, "research/trend_registry.json")
    original_handoff, handoff_chars, _ = git_read(current_ref, "research/trend_handoff.json")
    audit, _, _ = git_read(current_ref, "data/research/sector_discovery_audit.json")
    snapshot, _, _ = git_read(current_ref, "data/research/theme_evidence_snapshot.json")
    delta = build_delta(previous, original, original_handoff, previous_sha)
    proposed, handoff = validate_delta(previous, previous_handoff, delta, previous_sha, audit, snapshot)
    # Comparison is object equality, not byte equality: JSON key order/indentation can differ.
    assert proposed == original and handoff == original_handoff
    assert proposed["invalidated_history"][:len(previous["invalidated_history"])] == previous["invalidated_history"]
    from scripts.render_trend_report import render
    assert render(proposed, handoff) == render(original, original_handoff)
    with tempfile.TemporaryDirectory(prefix="trend-delta-replay-") as root:
        receipt = materialize_delta(previous_ref, current_ref, delta, Path(root) / "proposed")
        assert receipt["status"] == "PASS" and receipt["readback"] == "PASS"
        assert receipt["production_write"] is False
        assert json.loads((Path(receipt["output_dir"]) / "trend_registry.json").read_text("utf-8")) == original
        assert json.loads((Path(receipt["output_dir"]) / "trend_handoff.json").read_text("utf-8")) == original_handoff
    try:
        assemble_delta(previous, dict(delta, previous_registry_blob_sha="0" * 40), previous_sha)
    except ValueError as exc:
        assert str(exc) == "BASELINE_BLOB_MISMATCH"
    else:
        raise AssertionError("wrong baseline accepted")
    # Missing current-round review must still be rejected by the original migration gate.
    invalid = deepcopy(delta)
    reviews = invalid["scan_audit"]["state_migration_gate"]["reviews"]
    if reviews:
        reviews.pop()
        try:
            validate_delta(previous, previous_handoff, invalid, previous_sha, audit, snapshot)
        except ValueError as exc:
            assert str(exc).startswith("EXISTING_GATES_BLOCKED:")
        else:
            raise AssertionError("missing current review accepted")
    return {"previous_date": previous["trade_date"], "date": proposed["trade_date"],
            "previous_registry_blob_sha": previous_sha,
            "original_registry_and_handoff_chars": raw_chars + handoff_chars,
            "compact_original_pair_chars": len(compact(original)) + len(compact(original_handoff)),
            "delta_chars": len(compact(delta)), "existing_theme_patches": len(delta["existing_theme_patches"]),
            "new_themes": len(delta["new_themes"]), "appended_exit_history": len(delta["invalidated_history_append"]),
            "historical_exit_records_preserved": len(previous["invalidated_history"]),
            "state_migration_pass": True, "publication_pair_pass": True,
            "exact_objects_and_formal_report_pass": True, "scratch_readback_pass": True}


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
    parser.add_argument("--delta-replay", action="store_true", help="Replay consecutive frozen closes")
    parser.add_argument("--delta-file", type=Path, help="Apply a research decision delta to frozen source files")
    parser.add_argument("--output-dir", type=Path, help="New scratch directory outside the repository")
    parser.add_argument("--health-verified", action="store_true",
                        help="Caller has verified the exact source revision and workflow per protocol")
    args = parser.parse_args()
    if args.delta_file:
        if args.delta_replay or args.view or len(args.refs) != 2 or args.output_dir is None:
            parser.error("delta materialization requires previous/current input refs and --output-dir")
        delta = json.loads(args.delta_file.read_text(encoding="utf-8"))
        print(compact(materialize_delta(args.refs[0], args.refs[1], delta, args.output_dir)))
    elif args.delta_replay:
        if args.view or len(args.refs) < 2:
            parser.error("delta replay requires consecutive close refs and no phase view")
        for previous, current in zip(args.refs, args.refs[1:]):
            print(compact(replay_delta(previous, current)))
    elif args.view:
        if len(args.refs) != 1:
            parser.error("a phase view requires one frozen Git ref")
        if args.view == "industry" and not args.industry_id:
            parser.error("--industry-id is required for industry detail")
        print(compact(emit_view(args.refs[0], args.view, verified=args.health_verified,
                                industry_id=args.industry_id)))
    else:
        for ref in args.refs:
            print(compact(benchmark(ref)))
