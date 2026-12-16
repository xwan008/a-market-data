#!/usr/bin/env python3
"""Formal TOP1 handoff: full producer validation and identity-only monitoring projection."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

TOP1_POLICY="MODEL_TOP1_V1_6_R1"
RESULT_SCHEMA="trend_buy_result_v3"
HANDOFF_SCHEMA="trend_buy_handoff_v3"

FORMAL_RESULT_FIELDS = {
    "schema_version", "result_kind", "status", "mode", "production_eligible",
    "selection_policy", "prescreen_version", "run_id", "trade_date",
    "structure_trade_date", "structure_contract", "publication_audit", "coverage",
    "summary", "cross_industry_priority", "python_top5_by_industry", "model_top1_selection", "top1_decisions",
    "company_reviews", "top1_by_industry", "eligible", "excluded",
    "unverified", "fresh_mainline_provenance", "manual_full_rerun", "preopen_recovery",
}

# Previously published snapshots are read-only. Their extra metadata cannot be republished.
READABLE_RESULT_FIELDS = FORMAL_RESULT_FIELDS | {"focus_watchlist"}

HANDOFF_ITEM_FIELDS={"code","company_name","industry_code","industry_name","trend_name",
           "market_state","trend_state","current_price","trend_phase","transmission",
           "research_falsifier","selection_reason","strongest_counter","falsifier",
           "prediction","rank","trade_date"}
PREDICTION_FIELDS={"code","as_of_date","method","prediction_status","prediction_zone",
                      "not_buy_order","center_atr","width_atr","reason","market_source_blob",
                      "history_source_blob","model_source_blob","source_close","source_atr","source_features"}

def _validate_handoff(h):
    import math
    try:
        from . import trend_buy_price_prediction as predictor
    except ImportError:
        import trend_buy_price_prediction as predictor
    if (h.get("status")!="COMPLETE" or h.get("selection_policy")!=TOP1_POLICY
        or h.get("shadow") is not False or not isinstance(h.get("items"),list)
        or not h.get("source_run_id") or not h.get("source_formal_blob_sha")):
        raise ValueError("trend_handoff_invalid_envelope")
    seen, industries = set(),set()
    for rank,item in enumerate(h["items"],1):
        code=item.get("code")
        industry=item.get("industry_code")
        if (not isinstance(code,str) or len(code)!=6 or not code.isascii() or not code.isdigit()
            or code in seen or not isinstance(industry,str) or not industry or industry in industries
            or item.get("rank")!=rank or item.get("trade_date")!=h.get("trade_date")
            or item.get("market_state")!="趋势确认" or set(item)!=HANDOFF_ITEM_FIELDS):
            raise ValueError("invalid_handoff_identity_or_fields")
        seen.add(code); industries.add(industry)
        p=item.get("prediction")
        if (not isinstance(p,dict) or not set(p)<=PREDICTION_FIELDS
            or p.get("code")!=code or p.get("as_of_date")!=h.get("trade_date")
            or p.get("method")!=predictor.VERSION or p.get("not_buy_order") is not True):
            raise ValueError("invalid_price_prediction")
        z=p.get("prediction_zone")
        if p.get("prediction_status")=="UNAVAILABLE":
            if z is not None or not p.get("reason"):
                raise ValueError("invalid_missing_prediction")
        elif p.get("prediction_status")=="AVAILABLE":
            if (not isinstance(z,list) or len(z)!=2 or not all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in z)
                or z[0]>=z[1] or p.get("width_atr")!=.75):
                raise ValueError("invalid_prediction_zone")
            if (p.get("model_source_blob")!=predictor.SOURCE_MODEL_BLOB
                or not all(isinstance(p.get(k),str) and len(p[k])==40 for k in ("market_source_blob","history_source_blob"))):
                raise ValueError("invalid_prediction_provenance")
            verified=predictor.predict(code,h["trade_date"],p.get("source_close"),p.get("source_atr"),p.get("source_features"))
            if any(p.get(k)!=verified.get(k) for k in ("prediction_status","prediction_zone","center_atr","width_atr")):
                raise ValueError("prediction_recomputation_mismatch")
        else:
            raise ValueError("invalid_prediction_status")
    return h["items"]

def _top1_identity(row):
    if not isinstance(row,dict):
        raise ValueError("invalid_handoff_identity_or_fields")
    code,industry=row.get("code"),row.get("industry_code")
    if (not isinstance(code,str) or len(code)!=6 or not code.isascii() or not code.isdigit()
            or not isinstance(industry,str) or not industry):
        raise ValueError("invalid_handoff_identity_or_fields")
    return {"code":code,"industry_code":industry}

def _top1_rows(result, *, identity_only=False):
    """One formal selection/eligibility contract; only the projection differs."""
    decisions,groups,eligible=(result.get(k) for k in
                              ("top1_decisions","top1_by_industry","eligible"))
    if not all(isinstance(x,list) for x in (decisions,groups,eligible)) or len(groups)!=len(decisions):
        raise ValueError("top1_handoff_scope_mismatch")
    key=_top1_identity if identity_only else lambda row: row
    rows,industries=[],set()
    for d,g in zip(decisions,groups):
        if not isinstance(d,dict) or not isinstance(g,dict):
            raise ValueError("top1_handoff_scope_mismatch")
        industry=d.get("industry_code")
        if (not isinstance(industry,str) or not industry or industry!=g.get("industry_code")
                or type(d.get("monitoring_eligible")) is not bool):
            raise ValueError("top1_handoff_industry_mismatch")
        if industry in industries:
            raise ValueError("duplicate_top1_industry")
        industries.add(industry)
        candidate,items=d.get("candidate"),g.get("items")
        if d["monitoring_eligible"]:
            if (d.get("selection_status")!="COMPLETE" or d.get("candidate_status")!="ELIGIBLE"
                    or not isinstance(candidate,dict) or d.get("top1_code")!=candidate.get("code")
                    or candidate.get("industry_code")!=industry or not isinstance(items,list)
                    or len(items)!=1 or key(items[0])!=key(candidate)
                    or (not identity_only and candidate.get("trend_name")!=g.get("trend_name"))):
                raise ValueError("top1_handoff_scope_mismatch")
            rows.append(candidate)
        elif items!=[] or d.get("candidate_status")=="ELIGIBLE":
            raise ValueError("top1_handoff_scope_mismatch")
    if [key(x) for x in rows]!=[key(x) for x in eligible]:
        raise ValueError("top1_handoff_scope_mismatch")
    return rows

def project(result, formal_sha, *, for_publication=False):
    """Project an existing pair or enforce the current contract for a new publication."""
    if (result.get("schema_version")!=RESULT_SCHEMA
            or result.get("result_kind")!="a_share_trend_buy_result"
            or result.get("mode")!="FORMAL" or result.get("status")!="COMPLETE"
            or result.get("production_eligible") is not True):
        raise ValueError("not_completed_trend_result")
    if result.get("selection_policy")!=TOP1_POLICY:
        raise ValueError("invalid_selection_policy")
    allowed = FORMAL_RESULT_FIELDS if for_publication else READABLE_RESULT_FIELDS
    if not set(result) <= allowed:
        raise ValueError("unexpected_formal_result_fields")
    if not isinstance(formal_sha,str) or not formal_sha:
        raise ValueError("source_blob_sha_required")
    rows=[{**candidate,"rank":rank,"trade_date":result["trade_date"]}
          for rank,candidate in enumerate(_top1_rows(result),1)]
    if for_publication and ("cross_industry_priority" in result) != (len(rows) >= 2):
        raise ValueError("PRIORITY_SCOPE_MISMATCH")
    payload={"schema_version":HANDOFF_SCHEMA,"status":"COMPLETE","trade_date":result["trade_date"],
             "source_run_id":result.get("run_id"),"source_formal_blob_sha":formal_sha,
             "shadow":False,"selection_policy":TOP1_POLICY,"items":rows}
    _validate_handoff(payload)
    return payload

def monitoring_items(result, formal_sha, handoff):
    """Verify the formal TOP1 roster without inspecting its forecasts."""
    if (result.get("schema_version")!=RESULT_SCHEMA
            or result.get("result_kind")!="a_share_trend_buy_result"
            or result.get("status")!="COMPLETE" or result.get("mode")!="FORMAL"
            or result.get("production_eligible") is not True or result.get("selection_policy")!=TOP1_POLICY
            or not set(result) <= READABLE_RESULT_FIELDS
            or handoff.get("schema_version")!=HANDOFF_SCHEMA or handoff.get("status")!="COMPLETE"
            or handoff.get("shadow") is not False or handoff.get("selection_policy")!=TOP1_POLICY
            or not isinstance(formal_sha,str) or not formal_sha or handoff.get("source_formal_blob_sha")!=formal_sha
            or not result.get("run_id") or handoff.get("source_run_id")!=result["run_id"]
            or not result.get("trade_date") or handoff.get("trade_date")!=result["trade_date"]):
        raise ValueError("BASELINE_BUY_PAIR")
    try:
        rows=_top1_rows(result,identity_only=True)
        identities=[_top1_identity(row) for row in rows]
        items=handoff.get("items")
        if (not isinstance(items,list) or len({row["code"] for row in identities})!=len(rows)
                or [_top1_identity(row) for row in items]!=identities
                or any(row.get("rank")!=rank or row.get("trade_date")!=result["trade_date"]
                       for rank,row in enumerate(items,1))):
            raise ValueError("top1_handoff_scope_mismatch")
    except ValueError as exc:
        raise ValueError("BASELINE_TOP1_SCOPE") from exc
    return [{**identity,"industry_name":row.get("industry_name") if
             isinstance(row.get("industry_name"),str) and row["industry_name"] else None}
            for identity,row in zip(identities,rows)]

def validate_items(handoff):
    if handoff.get("schema_version")!=HANDOFF_SCHEMA or handoff.get("shadow") is not False:
        raise ValueError("trend_handoff_invalid_envelope")
    return _validate_handoff(handoff)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--result",required=True)
    ap.add_argument("--result-blob-sha",required=True)
    ap.add_argument("--output",required=True)
    args=ap.parse_args()
    inp=Path(args.result).resolve()
    out=Path(args.output).resolve()
    if inp==out:
        raise ValueError("input_and_output_must_differ")
    if out.name!="trend_buy_handoff.json":
        raise ValueError("formal handoff filename mismatch")
    result=json.loads(inp.read_text(encoding="utf-8"))
    data=project(result,args.result_blob_sha,for_publication=True)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"trade_date":data["trade_date"],"count":len(data["items"])}))

if __name__=="__main__":
    main()
