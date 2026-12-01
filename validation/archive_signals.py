"""Read-only, point-in-time archive of the two published A-share research products.

Writes ONLY validation/archive/<trade_date>/. The original board/universe
and superseded buy pairs remain immutable. This independent downstream reader
reconciles already-published formal Git commits; never writes research/.
"""
from __future__ import annotations

import argparse
import subprocess
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from buy_archive_revision import (PAIR, FORMAL, HANDOFF, sha_blob, read_pair,
                                  check_manifest, pair_identity, require, write_json,
                                  read_effective_formal, replacement_audit, promote_revision)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = {
    "trend_registry.json": "research/trend_registry.json",
    "trend_handoff.json": "research/trend_handoff.json",
    "trend_buy_formal_result.json": "research/trend_buy_formal_result.json",
    "trend_buy_handoff.json": "research/trend_buy_handoff.json",
}
ARCHIVE_ROOT = ROOT / "validation" / "archive"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)


def pinned_file(root, revision, path):
    return git(root, "show", revision + ":" + path)


def frozen_universe(registry: dict, trade_date: str, root=ROOT, publication="HEAD") -> dict:
    """Freeze *as-of* constituent identities, not constituents seen in the future."""
    result = {}
    for trend in registry.get("trends", []):
        codes, missing = set(), []
        industry_codes = trend.get("industry_codes") or []
        for industry in industry_codes:
            path = "data/low_risk/by_industry/" + str(industry) + "/manifest.json"
            try:
                m = json.loads(pinned_file(root, publication, path))
            except subprocess.CalledProcessError:
                missing.append(str(industry) + ":missing")
                continue
            if m.get("trade_date") != trade_date or m.get("industry_code") != industry:
                missing.append(str(industry) + ":stale_or_mismatched")
                continue
            entries = m.get("universe_company_codes") or []
            if not entries:
                missing.append(str(industry) + ":empty")
            codes.update(str(c).zfill(6) for c in entries if str(c).zfill(6).isdigit())
        result[trend["trend_name"]] = {
            "market_state": trend.get("market_state"),
            "trend_state": trend.get("trend_state"),
            "lifecycle_status": trend.get("lifecycle_status"),
            "first_seen_trade_date": trend.get("first_seen_trade_date"),
            "last_verified_trade_date": trend.get("last_verified_trade_date"),
            "industry_codes": industry_codes,
            "constituents": sorted(codes),
            "universe_issues": missing,
            "constituents_usable": bool(codes) and not missing,
        }
    return result


def archive(trade_date, publication, root=ROOT, archive_root=ARCHIVE_ROOT) -> str:
    dest = archive_root / trade_date
    if dest.exists():
        required = [*SOURCE, "universe.json", "manifest.json"]
        if not all((dest / name).is_file() for name in required):
            raise ValueError("PARTIAL_ARCHIVE_EXISTS:" + trade_date)
        archived = read_effective_formal(dest)
        current_raw = tuple(pinned_file(root, publication, SOURCE[name]) for name in PAIR)
        require(read_pair(dest) == current_raw,
                "BUY_ARCHIVE_EFFECTIVE_PAIR_OUT_OF_SYNC:" + trade_date)
        print("VALIDATION_ARCHIVE_EFFECTIVE_EXISTS", trade_date, archived.get("run_id"))
        return "existing"

    originals = {}
    for name, relpath in SOURCE.items():
        raw = pinned_file(root, publication, relpath)
        originals[name] = (raw, json.loads(raw))
        if originals[name][1].get("trade_date") != trade_date:
            print("VALIDATION_WAIT_FOR_SAME_DAY_RESEARCH", name, trade_date)
            return "waiting"

    registry = originals["trend_registry.json"][1]
    formal = originals["trend_buy_formal_result.json"][1]
    trend_handoff = originals["trend_handoff.json"][1]
    buy_handoff = originals["trend_buy_handoff.json"][1]
    audit = registry.get("scan_audit") or {}
    if (registry.get("status") != "COMPLETE"
            or not audit.get("full_market_scan_completed")
            or registry.get("generated_at", "")[:10] != trade_date):
        print("VALIDATION_WAIT_FOR_COMPLETE_CLOSE_RESEARCH", trade_date)
        return "waiting"
    if (formal.get("mode") != "FORMAL" or formal.get("status") != "COMPLETE"
            or formal.get("production_eligible") is not True):
        print("VALIDATION_WAIT_FOR_FORMAL_BUY_RESEARCH", trade_date)
        return "waiting"
    if (buy_handoff.get("status") != "COMPLETE"
            or buy_handoff.get("shadow") is not False
            or buy_handoff.get("source_run_id") != formal.get("run_id")
            or buy_handoff.get("source_formal_blob_sha")
                != sha_blob(originals["trend_buy_formal_result.json"][0])):
        print("VALIDATION_WAIT_FOR_VERIFIED_HANDOFF", trade_date)
        return "waiting"
    if trend_handoff.get("result_kind") != "a_share_trend_handoff":
        raise ValueError("TREND_HANDOFF_KIND_MISMATCH")

    if trade_date >= "2026-11-25":
        if (formal.get("selection_policy") != "MODEL_TOP1_V1_6_R1"
                or buy_handoff.get("selection_policy") != "MODEL_TOP1_V1_6_R1"):
            print("VALIDATION_WAIT_FOR_TOP1_POLICY", trade_date)
            return "waiting"
    universe = frozen_universe(registry, trade_date, root, publication)
    metadata = {
        "schema_version": 1,
        "trade_date": trade_date,
        "archived_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "research_run_id": formal["run_id"],
        "buy_publication_commit": publication,
        "archive_policy": "immutable_point_in_time_after_close",
        "constituents_frozen_at_archive": True,
        "sources": {
            name: {"path": rel, "git_blob_sha": sha_blob(originals[name][0])}
            for name, rel in SOURCE.items()
        },
        "trend_count": len(universe),
        "company_research_count": (sum(len(g["selected_codes"]) for g in formal["python_top5_by_industry"])
                                   if formal.get("selection_policy") == "MODEL_TOP1_V1_6_R1"
                                   else sum(len(formal.get(status, [])) for status in ("ready", "wait", "uncertain", "drop"))),
        "selection_policy": formal.get("selection_policy", "LEGACY_TOP5"),
        "risk_evaluated_count": sum(len(formal.get(status, [])) for status in ("ready", "wait", "uncertain", "drop")),
    }

    # Write the manifest last.  GitHub Actions stages/commits this new directory
    # only after the complete and verified source copies exist.
    dest.mkdir(parents=True, exist_ok=False)
    try:
        for name in SOURCE:
            (dest / name).write_bytes(originals[name][0])
        (dest / "universe.json").write_text(
            json.dumps(universe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (dest / "manifest.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        # A partial archive must never be published.
        for child in dest.glob("*"):
            child.unlink()
        dest.rmdir()
        raise
    print("VALIDATION_ARCHIVE_CREATED", trade_date, len(universe))
    return "created"


STATE = "archive_sync_state.json"


def ensure_first_parent(root, head, checkpoint):
    """Bounded shallow deepening; pinned HEAD never follows a concurrent push."""
    require(len(checkpoint) == 40 and all(c in "0123456789abcdef" for c in checkpoint),
            "BUY_ARCHIVE_INVALID_CHECKPOINT")
    for attempt in range(7):
        history = git(root, "rev-list", "--first-parent", head).decode().splitlines()
        if checkpoint in history:
            return
        if attempt == 6 or git(root, "rev-parse", "--is-shallow-repository").strip() != b"true":
            raise ValueError("BUY_ARCHIVE_CHECKPOINT_NOT_REACHABLE:" + checkpoint)
        git(root, "fetch", "--no-tags", "--deepen=64", "origin", "main")


def sync_published(root=ROOT, validation_root=None):
    """Replay missed formal publications from the main first-parent history.

    The authoritative production workflow already enforces the actual exchange
    preopen window and one-shot authorization. The reader verifies its exact
    committed pair and predecessor, not today's clock or later price outcomes.
    """
    base = validation_root or root / "validation"
    state_file = base / STATE
    checkpoint = load(state_file)["last_scanned_main_commit"]
    head = git(root, "rev-parse", "HEAD").decode().strip()
    ensure_first_parent(root, head, checkpoint)
    publications = git(root, "rev-list", "--first-parent", "--reverse",
                       checkpoint + ".." + head, "--", *(SOURCE[n] for n in PAIR)).decode().splitlines()
    for commit in publications:
        before = tuple(pinned_file(root, commit + "^1", SOURCE[name]) for name in PAIR)
        after = tuple(pinned_file(root, commit, SOURCE[name]) for name in PAIR)
        if before == after:
            continue
        require(all(x != y for x, y in zip(before, after)), "BUY_ARCHIVE_NON_ATOMIC_PUBLICATION")
        formal = json.loads(after[0])
        day = formal["trade_date"]
        pair_identity(after, day)
        provenance = formal.get("fresh_mainline_provenance", {})
        upstream = sha_blob(pinned_file(root, commit, SOURCE["trend_handoff.json"]))
        require(provenance.get("industry_handoff_sha") == upstream,
                "BUY_ARCHIVE_PUBLICATION_UPSTREAM_MISMATCH")
        published_at = datetime.fromisoformat(git(root, "show", "-s", "--format=%cI", commit).decode().strip())
        require(published_at.tzinfo is not None, "BUY_ARCHIVE_PUBLICATION_TIME_MISSING")
        dest = base / "archive" / day
        previous = json.loads(before[0])
        if previous.get("trade_date") == day:
            _, _, kind = replacement_audit(before, after, day)
            if kind == "manual_full_rerun":
                requested = datetime.fromisoformat(formal[kind]["requested_at"])
                require(requested.tzinfo is not None and requested <= published_at,
                        "BUY_ARCHIVE_AUTHORIZATION_AFTER_PUBLICATION")
            require(dest.exists(), "BUY_ARCHIVE_PREDECESSOR_NOT_ARCHIVED:" + day)
            promote_revision(dest, before, after, recorded_at=published_at.astimezone(
                ZoneInfo("Asia/Shanghai")).isoformat(), publication_commit=commit)
        else:
            require(not any(k in formal for k in ("manual_full_rerun", "preopen_recovery")),
                    "BUY_ARCHIVE_REVISION_WITHOUT_SAME_DATE_PREDECESSOR")
            result = archive(day, commit, root, base / "archive")
            require(result in ("created", "existing"), "BUY_ARCHIVE_CAPTURE_FAILED:" + day)
        print("BUY_ARCHIVE_PUBLICATION_SYNCED", day, formal["run_id"], commit)
    # Commit cursor and derived outputs together only after all publications
    # have passed. Non-fast-forward protection belongs to the archive workflow.
    write_json(state_file, {"schema_version": 1, "last_scanned_main_commit": head})
    print("BUY_ARCHIVE_SYNC_OK", checkpoint, head, len(publications))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.parse_args()
    sync_published()


if __name__ == "__main__":
    main()
