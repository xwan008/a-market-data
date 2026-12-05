"""Effective historical buy pair; immutable prior versions retained for audit.

Only the independent reader of already-authorized main publications promotes
a revision. Validation never re-ranks companies or reads prices to decide
which version is effective.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FORMAL = "trend_buy_formal_result.json"
HANDOFF = "trend_buy_handoff.json"
PAIR = (FORMAL, HANDOFF)
TZ = ZoneInfo("Asia/Shanghai")


def sha_blob(raw: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def read_pair(folder):
    return tuple((folder / name).read_bytes() for name in PAIR)


def pair_identity(raw, day):
    f, h = (json.loads(x) for x in raw)
    require(f.get("trade_date") == h.get("trade_date") == day,
            "BUY_ARCHIVE_DATE_MISMATCH")
    require(f.get("mode") == "FORMAL" and f.get("status") == "COMPLETE"
            and f.get("production_eligible") is True
            and h.get("status") == "COMPLETE" and h.get("shadow") is False,
            "BUY_ARCHIVE_NOT_FORMAL")
    run = f.get("run_id")
    require(isinstance(run, str) and re.fullmatch(r"[A-Za-z0-9_-]+", run)
            and h.get("source_run_id") == run
            and h.get("source_formal_blob_sha") == sha_blob(raw[0]),
            "BUY_ARCHIVE_PAIR_MISMATCH")
    require(f.get("selection_policy") == h.get("selection_policy") == "MODEL_TOP1_V1_6_R1",
            "BUY_ARCHIVE_POLICY_MISMATCH")
    require([x["code"] for x in h["items"]]
            == [x["top1_code"] for x in f["top1_decisions"]
                if x["risk_status"] in ("READY", "WAIT")],
            "BUY_ARCHIVE_TOP1_SCOPE_MISMATCH")
    return {"run_id": run, "formal_blob_sha": sha_blob(raw[0]),
            "handoff_blob_sha": sha_blob(raw[1])}


def replacement_audit(old, new, day):
    prior, current = pair_identity(old, day), pair_identity(new, day)
    f = json.loads(new[0])
    kinds = [k for k in ("manual_full_rerun", "preopen_recovery") if k in f]
    require(len(kinds) == 1 and prior["run_id"] != current["run_id"],
            "BUY_ARCHIVE_UNAUTHORIZED_REPLACEMENT")
    kind = kinds[0]
    audit = f[kind]
    require(isinstance(audit, dict)
            and audit.get("supersedes_run_id") == prior["run_id"]
            and audit.get("supersedes_formal_blob_sha") == prior["formal_blob_sha"]
            and audit.get("supersedes_handoff_blob_sha") == prior["handoff_blob_sha"],
            "BUY_ARCHIVE_SUPERSEDES_MISMATCH")
    if kind == "manual_full_rerun":
        require(audit.get("mode") == "USER_AUTHORIZED_FULL_RERUN"
                and audit.get("trade_date") == day and audit.get("request_id")
                and audit.get("requested_at") and audit.get("reason"),
                "BUY_ARCHIVE_MANUAL_AUTHORIZATION_MISSING")
    else:
        require(audit.get("reason") == "RETRY_INCOMPLETE_RESEARCH_BEFORE_NEXT_OPEN"
                and audit.get("retried_industries"),
                "BUY_ARCHIVE_RECOVERY_AUDIT_MISSING")
    return prior, current, kind


def check_manifest(folder, manifest, day):
    raw = read_pair(folder)
    identity = pair_identity(raw, day)
    require(manifest.get("trade_date") == day
            and manifest.get("research_run_id") == identity["run_id"]
            and manifest["sources"][FORMAL]["git_blob_sha"] == identity["formal_blob_sha"]
            and manifest["sources"][HANDOFF]["git_blob_sha"] == identity["handoff_blob_sha"],
            "BUY_ARCHIVE_MANIFEST_MISMATCH")
    return raw, identity


def verify_effective_archive(folder):
    """Validate effective pair and every recorded supersession; fail closed."""
    manifest = json.loads((folder / "manifest.json").read_bytes())
    day = folder.name
    raw, current = check_manifest(folder, manifest, day)
    history = manifest.get("buy_revision_history", [])
    require(isinstance(history, list), "BUY_ARCHIVE_REVISION_HISTORY_INVALID")
    previous = None
    last = None
    seen = set()
    for row in history:
        run = row["run_id"]
        require(isinstance(run, str) and re.fullmatch(r"[A-Za-z0-9_-]+", run)
                and run not in seen and row["audit_path"] == "revisions/" + run,
                "BUY_ARCHIVE_REVISION_PATH_INVALID")
        seen.add(run)
        saved = folder / row["audit_path"]
        saved_manifest = json.loads((saved / "manifest.json").read_bytes())
        old, identity = check_manifest(saved, saved_manifest, day)
        require(all(row.get(k) == v for k, v in identity.items()),
                "BUY_ARCHIVE_REVISION_IDENTITY_MISMATCH")
        if previous is not None:
            _, successor, kind = replacement_audit(previous, old, day)
            require(last["superseded_by_run_id"] == successor["run_id"]
                    and last["revision_kind"] == kind,
                    "BUY_ARCHIVE_REVISION_CHAIN_MISMATCH")
        previous, last = old, row
    if previous is not None:
        _, successor, kind = replacement_audit(previous, raw, day)
        require(last["superseded_by_run_id"] == successor["run_id"]
                and last["revision_kind"] == kind and current["run_id"] not in seen,
                "BUY_ARCHIVE_REVISION_CHAIN_MISMATCH")
    return json.loads(raw[0])


def read_effective_formal(folder):
    # Legacy archives have their original schema; only revised dates use the
    # new chain contract. Never fall back to a superseded file on corruption.
    manifest = json.loads((folder / "manifest.json").read_bytes())
    if ("buy_revision_history" in manifest
            or manifest.get("archive_policy") == "immutable_with_preopen_buy_revisions"
            or (folder / "revisions").exists()):
        require(bool(manifest.get("buy_revision_history")),
                "BUY_ARCHIVE_REVISION_HISTORY_MISSING")
        return verify_effective_archive(folder)
    return json.loads((folder / FORMAL).read_bytes())


def promote_revision(folder, previous, current, recorded_at=None, publication_commit=None):
    """Reconcile an already-published main revision with its exact predecessor.

    The caller verifies the pinned publication and its actual upstream handoff.
    The original board/universe remains frozen even if the board was corrected
    before the buy rerun; analysis must not mix that different board benchmark.
    """
    day = folder.name
    prior, new, kind = replacement_audit(previous, current, day)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    archived, archived_id = check_manifest(folder, manifest, day)
    if manifest.get("buy_revision_history"):
        verify_effective_archive(folder)
    if archived == current:
        require(bool(manifest.get("buy_revision_history")),
                "BUY_ARCHIVE_EXISTING_REVISION_MISSING_AUDIT")
        return "existing"
    require(archived == previous and archived_id == prior,
            "BUY_ARCHIVE_PREDECESSOR_NOT_EFFECTIVE")
    f = json.loads(current[0])
    upstream = f.get("fresh_mainline_provenance", {}).get("industry_handoff_sha")
    require(bool(upstream), "BUY_ARCHIVE_PUBLICATION_UPSTREAM_MISSING")
    saved = folder / "revisions" / prior["run_id"]
    require(not saved.exists(), "BUY_ARCHIVE_REVISION_ALREADY_EXISTS")
    original_manifest = (folder / "manifest.json").read_bytes()
    saved.mkdir(parents=True, exist_ok=False)
    for name, data in zip(PAIR, previous):
        (saved / name).write_bytes(data)
    (saved / "manifest.json").write_bytes(original_manifest)
    row = {**prior, "superseded_by_run_id": new["run_id"],
           "revision_kind": kind, "audit_path": "revisions/" + prior["run_id"],
           "recorded_at": recorded_at or datetime.now(TZ).isoformat()}
    if publication_commit is not None:
        row["publication_commit"] = publication_commit
        manifest["buy_publication_commit"] = publication_commit
    manifest["buy_source_industry_handoff_sha"] = upstream
    manifest.setdefault("buy_revision_history", []).append(row)
    manifest["archive_policy"] = "immutable_with_preopen_buy_revisions"
    manifest["research_run_id"] = new["run_id"]
    for name, data in zip(PAIR, current):
        manifest["sources"][name]["git_blob_sha"] = sha_blob(data)
        (folder / name).write_bytes(data)
    manifest["selection_policy"] = f["selection_policy"]
    manifest["company_research_count"] = sum(len(g["selected_codes"])
                                             for g in f["python_top5_by_industry"])
    manifest["risk_evaluated_count"] = sum(len(f.get(s, []))
                                          for s in ("ready", "wait", "uncertain", "drop"))
    write_json(folder / "manifest.json", manifest)
    verify_effective_archive(folder)
    return "revised"
