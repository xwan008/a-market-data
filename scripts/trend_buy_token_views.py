"""Read-only model input and post-publication report views.

The authoritative admission, evidence, result and handoff remain unchanged.
No scoring, model calls, network collection, publication or state decisions.
"""
import argparse
from copy import deepcopy
import hashlib
from itertools import groupby
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import freeze_trend_buy_fund_flow as funds
from scripts import trend_buy_handoff as handoff
from scripts.validate_theme_handoff_routes import routes_by_industry
from scripts.research_model_top1 import industry_health, normalize_evidence, validate_published_priority

ADMISSION = "research/trend_buy_candidates/latest.json"
EVIDENCE = "research/trend_buy_company_reviews/latest.json"
FORMAL = "research/trend_buy_formal_result.json"
HANDOFF = "research/trend_buy_handoff.json"
SECTORS = "data/research/sector_discovery_audit.json"


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def pack(rows):
    """Contiguous same-schema blocks preserve row order and missing vs null."""
    return [{"columns": list(keys), "rows": [[r[k] for k in keys] for r in group]}
            for keys, group in groupby(rows, key=lambda r: tuple(sorted(r)))]


def unpack(blocks):
    rows = []
    for block in blocks:
        cols = block["columns"]
        require(len(cols) == len(set(cols)), "DUPLICATE_COLUMNS")
        for values in block["rows"]:
            require(len(values) == len(cols), "COLUMN_COUNT_MISMATCH")
            rows.append(dict(zip(cols, values)))
    return rows


def restore_admission(view):
    admission = deepcopy(view["admission"])
    for group in admission["fund_flow"]["groups"]:
        for stock in group["stocks"].values():
            stock["daily"] = unpack(stock["daily"])
            windows = stock["windows"]
            values = unpack(windows["blocks"])
            require(len(values) == len(windows["keys"]) == len(set(windows["keys"])),
                    "WINDOW_KEYS_MISMATCH")
            stock["windows"] = dict(zip(windows["keys"], values))
    return admission


def fund_view(raw):
    """Encode the entire admission, not an opinionated selection of facts."""
    admission = json.loads(raw)
    funds.validate(admission, admission["fund_flow"])
    reduced = deepcopy(admission)
    for group in reduced["fund_flow"]["groups"]:
        for stock in group["stocks"].values():
            stock["daily"] = pack(stock["daily"])
            windows = stock["windows"]
            stock["windows"] = {"keys": list(windows), "blocks": pack(windows.values())}
    view = {"format": "trend_buy_admission_columnar_v1",
            "source_admission_blob": blob(raw), "admission": reduced}
    recovered = restore_admission(view)
    require(canonical(recovered) == canonical(admission), "ADMISSION_ROUNDTRIP_MISMATCH")
    funds.validate(recovered, recovered["fund_flow"])
    return view


def git_bytes(ref, path):
    return subprocess.check_output(["git", "show", f"{ref}:{path}"], cwd=ROOT)


def publication_view(formal_raw, handoff_raw, admission_raw, evidence_raw, *, upstream_raw, index_raw):
    """Verify exact published source binding, then project report-only fields.

    This checks a frozen snapshot; it does not assert Actions success,
    live main READBACK, or independently verify external research facts.
    Production would call it only after existing successful byte-wise readback.
    """
    f, h, a, e = map(json.loads, (formal_raw, handoff_raw, admission_raw, evidence_raw))
    e = normalize_evidence(admission_raw, e, handoff=json.loads(upstream_raw))
    sha = blob(formal_raw)
    expected = handoff.project(f, sha)
    # Compare the full archived rows, including metadata omitted from new reports.
    for row, source in zip(expected["items"], f["eligible"]):
        row.update(source)
    require(canonical(expected) == canonical(h), "HANDOFF_PROJECTION_MISMATCH")
    provenance = f["fresh_mainline_provenance"]
    sources = {"company_research_admission_sha": blob(admission_raw),
               "company_review_sha": blob(evidence_raw),
               "industry_handoff_sha": blob(upstream_raw),
               "frozen_company_index_sha": blob(index_raw)}
    require(all(provenance.get(k) == v for k, v in sources.items()), "PUBLICATION_SOURCE_BLOB_MISMATCH")
    day = f["trade_date"]
    require(day == a["trade_date"] == e["as_of_date"] == f["structure_trade_date"]
            == provenance["source_trade_date"] == json.loads(upstream_raw)["trade_date"]
            == json.loads(index_raw)["trade_date"], "PUBLICATION_DATE_MISMATCH")
    s = f["model_top1_selection"]
    require(s["source_blob"] == sources["company_research_admission_sha"]
            and canonical(s) == canonical(e["top1_selection"])
            and canonical(f["company_reviews"]) == canonical(e["reviews"])
            and canonical(f["python_top5_by_industry"]) == canonical(a["industries"]),
            "PUBLICATION_EVIDENCE_MISMATCH")
    require(e.get("explicit_no_prior_formal_or_archive_input") is True
            and provenance.get("old_formal_or_replay_used_as_input") is False,
            "FRESH_RESEARCH_REQUIRED")
    funds.validate_selections(a, s)
    groups = a["industries"]
    items, decisions = s["items"], f["top1_decisions"]
    require(len(groups) == len(items) == len(decisions), "GROUP_SCOPE_MISMATCH")
    selected = [code for group in groups for code in group["selected_codes"]]
    require(len(selected) == len(set(selected)) == a["selected_company_count"]
            == f["coverage"]["selected"], "COMPANY_SCOPE_MISMATCH")
    reviews = {r["code"]: r for r in f["company_reviews"]}
    require(len(reviews) == len(f["company_reviews"]) == len(selected)
            and set(reviews) == set(selected), "REVIEW_SCOPE_MISMATCH")
    reports = []
    routes = routes_by_industry(json.loads(upstream_raw)["signals"])
    for group, selection, decision in zip(groups, items, decisions):
        industry, codes = group["industry_code"], group["selected_codes"]
        require(industry == selection["industry_code"] == decision["industry_code"]
                and codes == selection["candidate_codes"] == decision["candidate_codes"]
                and selection["top1_code"] == decision["top1_code"]
                and selection["status"] == decision["selection_status"], "DECISION_SCOPE_MISMATCH")
        require(industry in routes, "REPORT_ROUTE_MISSING")
        matrix = selection.get("research_matrix", {})
        # Keep complete dynamic comparisons, non-selection reasons and counterevidence;
        # use exact compact status plus complete exceptional cells. Raw evidence stays
        # in the source record, addressable by code/category.
        status = {code: {cat: cell.get("status") for cat, cell in row.items()}
                  for code, row in matrix.items()}
        gaps = {code: {cat: cell for cat, cell in row.items()
                       if cell.get("status") not in ("VERIFIED_FACT", "NO_NEW_VERIFIED_EVENT")}
                for code, row in matrix.items()}
        gaps = {code: cells for code, cells in gaps.items() if cells}
        candidate = decision.get("candidate")
        reason = decision.get("candidate_reason")
        if candidate is not None:
            if "prediction" in candidate and decision.get("candidate_status") == "ELIGIBLE":
                reason = "研究证据与硬资格有效"
            candidate = handoff.research_fields(candidate)
        reports.append({
            "industry_code": industry, "trend_name": routes[industry][0]["trend_name"],
            **({"source_themes": [s["trend_name"] for s in routes[industry]]}
               if len(routes[industry]) > 1 else {}),
            "python_top5": group, "selection_status": selection["status"],
            "top1_code": selection["top1_code"], "selection_reason": selection["reason"],
            "candidate_status": decision.get("candidate_status"),
            "candidate_reason": reason,
            "monitoring_eligible": decision["monitoring_eligible"],
            "candidate": candidate,
            "comparison_reasons": selection.get("comparison_reasons"),
            "dynamic_comparison": selection.get("dynamic_comparison"),
            "strongest_counter": selection.get("strongest_counter"),
            "falsifier": selection.get("falsifier"),
            "material_conflicts": selection.get("material_conflicts"),
            "completion_gate": selection.get("completion_gate"),
            "research_status": status, "exceptional_research_cells": gaps,
            "company_evidence": {code: {
                "transmission": reviews[code].get("transmission"),
                "evidence_gap": reviews[code].get("evidence_gap"),
                "source_materials": reviews[code].get("source_materials", []),
            } for code in codes},
        })
    require(f["publication_audit"] and all(v is True for v in f["publication_audit"].values()),
            "PUBLICATION_AUDIT_NOT_PASSED")
    # Historical pairs without a comparison are read as published, never backfilled.
    if "priority_assessment" in e or "cross_industry_priority" in f:
        validate_published_priority(f, e)
    view = {"format": "trend_buy_report_view_v1",
            "trade_date": day, "run_id": f["run_id"], "selection_policy": f["selection_policy"],
            "actions_run_id": provenance["github_actions_run_id"],
            "source_blobs": {"formal": sha, "handoff": blob(handoff_raw), **sources},
            "snapshot_validation": "PASS", "live_readback_verified": False,
            "coverage": f["coverage"], "summary": f["summary"],
            "publication_audit": f["publication_audit"],
            "groups": reports, "monitoring_codes": [x["code"] for x in h["items"]],
            "revision": {k: f[k] for k in ("manual_full_rerun", "preopen_recovery") if k in f}}
    if "cross_industry_priority" in f:
        view["cross_industry_priority"] = f["cross_industry_priority"]
    return view


def replay(ref, mode):
    source = ref
    if mode == "both":
        # Later refreshes can replace input files without publishing a new report.
        source = subprocess.check_output(
            ["git", "log", "-1", "--format=%H", "--end-of-options", ref, "--", FORMAL, HANDOFF],
            cwd=ROOT, text=True).strip()
        require(source, "REPORT_PUBLICATION_NOT_FOUND")
    raw = git_bytes(source, ADMISSION)
    view = fund_view(raw)
    decoded = json.loads(raw)
    result = {"ref": ref, "trade_date": decoded["trade_date"],
              "candidate_count": decoded["selected_company_count"],
              "fund_daily_count": sum(len(s["daily"]) for g in decoded["fund_flow"]["groups"]
                                      for s in g["stocks"].values()),
              "admission_raw_chars": len(raw.decode("utf-8")),
              "admission_minified_chars": len(compact(decoded)),
              "fund_view_chars": len(compact(view)), "fund_roundtrip": "PASS"}
    if mode == "both":
        f, h, e = (git_bytes(source, path) for path in (FORMAL, HANDOFF, EVIDENCE))
        report = publication_view(f, h, raw, e,
            upstream_raw=git_bytes(source, "research/trend_handoff.json"),
            index_raw=git_bytes(source, "data/low_risk/index.json"))
        result.update(publication_commit=source, formal_raw_chars=len(f.decode("utf-8")),
                      handoff_raw_chars=len(h.decode("utf-8")),
                      evidence_raw_chars=len(e.decode("utf-8")),
                      report_view_chars=len(compact(report)), publication_projection="PASS",
                      monitoring_codes=report["monitoring_codes"])
    return result


def validate_objective(snapshot, admission):
    original = {k:v for k,v in admission.items()
                if k not in ("fund_flow", "manual_rerun_request_id")}
    require(canonical(snapshot["admission"]) == canonical(original),
            "OBJECTIVE_ADMISSION_MISMATCH")
    groups = snapshot["groups"]
    require(len(groups) == len(admission["industries"]), "OBJECTIVE_GROUP_SCOPE")
    for group, expected in zip(groups, admission["industries"]):
        require(group["industry_code"] == expected["industry_code"]
                and [x["code"] for x in group["companies"]] == expected["selected_codes"],
                "OBJECTIVE_COMPANY_SCOPE")
        for row in group["companies"]:
            code = row["code"]
            require(row["prescreen"]["code"] == row["prescreen_audit"]["code"]
                    == row["frozen_company"]["code"] == code
                    and row["prescreen"]["asof_date"] == admission["trade_date"],
                    "OBJECTIVE_COMPANY_IDENTITY")
    return groups


def checked_main_bytes(paths):
    """Read exact local published bytes and compare with fetched main snapshot."""
    published = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    observed = subprocess.check_output(["git","rev-parse","origin/main"],cwd=ROOT,text=True).strip()
    raw = {}
    for path in paths:
        raw[path] = git_bytes(published,path)
        require(raw[path] == git_bytes(observed,path), "MAIN_READBACK_MISMATCH:"+path)
    return published, observed, raw


def comparison_facts(groups, admission, audit):
    """Project verified model inputs only. Keep the full SW3 distinct from the shortlist."""
    require(audit["trade_date"] == admission["trade_date"], "SECTOR_AUDIT_DATE_MISMATCH")
    sectors = {s["id"]: s for s in audit["sectors"] if s["kind"] == "industry"}
    result = {}
    for group, flow in zip(groups, admission["fund_flow"]["groups"], strict=True):
        industry = group["industry_code"]
        require(industry == flow["industry_code"], "COMPARISON_INDUSTRY_MISMATCH")
        sector = sectors.get("industry:" + industry, {})
        benchmark = sector.get("median_5d_pct")
        stocks = {}
        for row in group["companies"]:
            code = row["code"]
            returns = row["prescreen"]["history"]["returns_pct"]
            facts = {
                "return_5d_pct": returns["5"], "return_20d_pct": returns["20"],
                "excess_5d_pp": (round(returns["5"] - benchmark, 6)
                                 if benchmark is not None else None),
            }
            stocks[code] = facts
            if flow["status"] != "VERIFIED":
                continue
            stock = flow["stocks"][code]
            windows = stock["windows"]
            days = stock["daily"][-5:]
            inflows = [max(0, d["main_net_cny"]) for d in days]
            total = sum(inflows)
            facts.update(
                net_1d_pct=windows["1"]["net_pct"], net_5d_pct=windows["5"]["net_pct"],
                positive_days_5d=windows["5"]["positive_days"],
                peak_inflow_share_pct=round(100 * max(inflows) / total, 6) if total else None,
            )
            for key, part in (("prior_2d_net_pct", days[:2]), ("recent_3d_net_pct", days[2:])):
                net = sum(d["main_net_cny"] for d in part)
                facts[key] = round(100 * net / sum(d["amount_cny"] for d in part), 6)
        result[industry] = {
            "sector": {k: sector.get(k) for k in (
                "usable_5d_count", "median_3d_pct", "median_5d_pct", "breadth_3d",
                "breadth_5d", "relative_1d_vs_market_median_pct", "median_volume_ratio_vs_20d")},
            "fund_status": flow["status"], "provider": flow.get("provider"), "stocks": stocks,
        }
    return result


def candidate_readback(snapshot, run_id):
    upstream = "research/trend_handoff.json"
    published, observed, raw = checked_main_bytes([ADMISSION, upstream, SECTORS])
    admission = json.loads(raw[ADMISSION])
    groups = validate_objective(snapshot, admission)
    # Refuse a rebased view if its underlying objective inputs changed.
    subprocess.check_call(["git","diff","--quiet",snapshot["input_commit"],published,"--",
                           "data/shards","data/history_shards","data/low_risk",
                           "data/research/core_profit_refresh_latest.json", SECTORS,
                           "research/trend_handoff.json","scripts"],cwd=ROOT)
    require(admission["source"]["confirmed_handoff_sha256"] == hashlib.sha256(raw[upstream]).hexdigest(),
            "HEALTH_HANDOFF_SOURCE_MISMATCH")
    return {**fund_view(raw[ADMISSION]), "objective_groups":groups,
            "comparison_facts":comparison_facts(groups, admission, json.loads(raw[SECTORS])),
            "industry_health":industry_health(json.loads(raw[upstream])),
            "input_commit":snapshot["input_commit"],"published_commit":published,
            "readback_commit":observed,"actions_run_id":str(run_id),
            "trade_date":admission["trade_date"],"live_readback_verified":True}


def report_readback(run_id):
    upstream, index = "research/trend_handoff.json", "data/low_risk/index.json"
    published, observed, raw = checked_main_bytes([FORMAL,HANDOFF,ADMISSION,EVIDENCE,upstream,index])
    view = publication_view(raw[FORMAL],raw[HANDOFF],raw[ADMISSION],raw[EVIDENCE],
                            upstream_raw=raw[upstream],index_raw=raw[index])
    require(str(view["actions_run_id"]) == str(run_id), "REPORT_ACTIONS_RUN_MISMATCH")
    view.update(published_commit=published,readback_commit=observed,live_readback_verified=True)
    return view


def emit_view_log(view):
    """Chunk the exact compact JSON for read-only clients unable to open ZIPs."""
    payload=compact(view)
    chunks=[payload[i:i+3000] for i in range(0,len(payload),3000)]
    digest=hashlib.sha256(payload.encode("utf-8")).hexdigest()
    print("TREND_BUY_VIEW_BEGIN "+compact({"chunks":len(chunks),"sha256":digest}))
    for i,chunk in enumerate(chunks):
        print("TREND_BUY_VIEW_CHUNK "+compact({"i":i,"text":chunk}))
    print("TREND_BUY_VIEW_END "+digest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ref",nargs="?")
    parser.add_argument("--mode", choices=("both", "fund"), default="both")
    parser.add_argument("--candidate-readback",type=Path)
    parser.add_argument("--report-readback",action="store_true")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--emit-log",action="store_true")
    args = parser.parse_args()
    if args.candidate_readback is not None or args.report_readback:
        import os
        require(args.ref is None and args.output is not None
                and not (args.candidate_readback and args.report_readback), "VIEW_CLI_SCOPE")
        run_id=os.environ["GITHUB_RUN_ID"]
        view=(candidate_readback(json.loads(args.candidate_readback.read_bytes()),run_id)
              if args.candidate_readback is not None else report_readback(run_id))
        args.output.write_text(compact(view),encoding="utf-8")
        if args.emit_log:
            emit_view_log(view)
    else:
        require(args.ref is not None and args.output is None and not args.emit_log,"REPLAY_CLI_SCOPE")
        print(compact(replay(args.ref, args.mode)))


if __name__ == "__main__":
    main()
