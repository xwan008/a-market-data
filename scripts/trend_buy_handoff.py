#!/usr/bin/env python3
"""Versioned trend-entry handoff projection and semantic validation.

Projects current v3 TOP1 research and display-only forecasts.
Legacy v2 projection is retained for immutable historical reads.
Published handoffs require an eligible, completed formal research result.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

TOP1_POLICY="MODEL_TOP1_V1_6_R1"

WAIT_REASONS={"WAIT_BREAKOUT","WAIT_PULLBACK","WAIT_CONFIRMATION","WAIT_RISK_REWARD"}
SETUPS={"BREAKOUT","PULLBACK"}
PROJECT_FIELDS=(
    "code","company_name","trend_name","industry_code","industry_name","current_price",
    "market_state","trend_state","status","wait_reason","setup_type","entry_zone",
    "entry_trigger","max_entry_price","invalidation_price","invalidation_rule",
    "initial_risk_pct","upside_to_resistance_R","exit_plan","decision_reason",
    "transmission","research_falsifier",
)
ALLOWED_ITEM_FIELDS=set(PROJECT_FIELDS)|{"rank","trade_date","watch_reference",
                                          "attention_rank","attention_judgement"}
# An unconfirmed WAIT carries research observations, never an executable order or exit contract.
TRADE_PLAN_FIELDS=("setup_type","entry_zone","entry_trigger","max_entry_price",
                   "invalidation_price","invalidation_rule","initial_risk_pct",
                   "upside_to_resistance_R","exit_plan")

def positive(v):
    return type(v) in (int,float) and v>0

# v3: only research identity and one display-only statistical forecast.
# v2 readers remain for immutable archived/pre-cutover paired publications.
V3_FIELDS={"code","company_name","industry_code","industry_name","trend_name",
           "market_state","trend_state","current_price","trend_phase","transmission",
           "research_falsifier","selection_reason","strongest_counter","falsifier",
           "prediction","rank","trade_date"}
V3_PREDICTION_FIELDS={"code","as_of_date","method","prediction_status","prediction_zone",
                      "not_buy_order","center_atr","width_atr","reason","market_source_blob",
                      "history_source_blob","model_source_blob","source_close","source_atr","source_features"}

def _validate_v3(h):
    import math
    if (h.get("status")!="COMPLETE" or h.get("selection_policy")!=TOP1_POLICY
        or type(h.get("shadow")) is not bool or not isinstance(h.get("items"),list)
        or not h.get("source_run_id") or not h.get("source_formal_blob_sha")):
        raise ValueError("trend_handoff_invalid_envelope")
    seen, industries = set(),set()
    for rank,item in enumerate(h["items"],1):
        code=item.get("code")
        industry=item.get("industry_code")
        if (not isinstance(code,str) or len(code)!=6 or not code.isascii() or not code.isdigit()
            or code in seen or not isinstance(industry,str) or not industry or industry in industries
            or item.get("rank")!=rank or item.get("trade_date")!=h.get("trade_date")
            or item.get("market_state")!="趋势确认" or set(item)!=V3_FIELDS):
            raise ValueError("invalid_v3_identity_or_fields")
        seen.add(code); industries.add(industry)
        p=item.get("prediction")
        if (not isinstance(p,dict) or not set(p)<=V3_PREDICTION_FIELDS
            or p.get("code")!=code or p.get("as_of_date")!=h.get("trade_date")
            or p.get("method")!="AD_MID_075_ATR_V1" or p.get("not_buy_order") is not True):
            raise ValueError("invalid_price_prediction")
        z=p.get("prediction_zone")
        if p.get("prediction_status")=="UNAVAILABLE":
            if z is not None or not p.get("reason"):
                raise ValueError("invalid_missing_prediction")
        elif p.get("prediction_status")=="AVAILABLE":
            if (not isinstance(z,list) or len(z)!=2 or not all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in z)
                or z[0]>=z[1] or p.get("width_atr")!=.75):
                raise ValueError("invalid_prediction_zone")
            try:
                from . import trend_buy_price_prediction as predictor
            except ImportError:
                import trend_buy_price_prediction as predictor
            if (p.get("model_source_blob")!=predictor.SOURCE_MODEL_BLOB
                or not all(isinstance(p.get(k),str) and len(p[k])==40 for k in ("market_source_blob","history_source_blob"))):
                raise ValueError("invalid_prediction_provenance")
            verified=predictor.predict(code,h["trade_date"],p.get("source_close"),p.get("source_atr"),p.get("source_features"))
            if any(p.get(k)!=verified.get(k) for k in ("prediction_status","prediction_zone","center_atr","width_atr")):
                raise ValueError("prediction_recomputation_mismatch")
        else:
            raise ValueError("invalid_prediction_status")
    return h["items"]

def _project_v3(result, formal_sha, shadow):
    if result.get("status")!="COMPLETE" or (result.get("production_eligible") is not True and not shadow):
        raise ValueError("not_completed_trend_result")
    if result.get("selection_policy")!=TOP1_POLICY:
        raise ValueError("LEGACY_TOP5_FORMAL_DISABLED_USE_MODEL_TOP1")
    if "top5_by_theme" in result:
        raise ValueError("AMBIGUOUS_LEGACY_TOP5_FIELD")
    if not isinstance(formal_sha,str) or not formal_sha:
        raise ValueError("source_blob_sha_required")
    decisions=result.get("top1_decisions")
    groups=result.get("top1_by_industry")
    if not isinstance(decisions,list) or not isinstance(groups,list) or len(groups)!=len(decisions):
        raise ValueError("top1_handoff_scope_mismatch")
    rows=[]
    for d,g in zip(decisions,groups):
        industry=d.get("industry_code")
        candidate=d.get("candidate")
        if industry!=g.get("industry_code") or type(d.get("monitoring_eligible")) is not bool:
            raise ValueError("top1_handoff_industry_mismatch")
        if d["monitoring_eligible"]:
            if (d.get("selection_status")!="COMPLETE" or d.get("candidate_status")!="ELIGIBLE"
                or not isinstance(candidate,dict) or d.get("top1_code")!=candidate.get("code")
                or candidate.get("industry_code")!=industry or candidate.get("trend_name")!=g.get("trend_name")
                or g.get("items")!=[candidate]):
                raise ValueError("top1_handoff_scope_mismatch")
            rows.append({**candidate,"rank":len(rows)+1,"trade_date":result["trade_date"]})
        elif g.get("items")!=[] or d.get("candidate_status")=="ELIGIBLE":
            raise ValueError("top1_handoff_scope_mismatch")
    if [d["candidate"] for d in decisions if d["monitoring_eligible"]]!=result.get("eligible"):
        raise ValueError("top1_handoff_scope_mismatch")
    if len({d["industry_code"] for d in decisions})!=len(decisions):
        raise ValueError("duplicate_top1_industry")
    payload={"schema_version":"trend_buy_handoff_v3","status":"COMPLETE","trade_date":result["trade_date"],
             "source_run_id":result.get("run_id"),"source_formal_blob_sha":formal_sha,
             "shadow":shadow,"selection_policy":TOP1_POLICY,"items":rows}
    _validate_v3(payload)
    return payload

def monitoring_items(result, formal_sha, handoff):
    """Verify only the official TOP1 identity projection for intraday use.

    The producer's full price-prediction validation is unchanged. Monitoring
    never reads prediction fields, recomputes a price, or compares them.
    """
    if (result.get("schema_version") != "trend_buy_result_v3"
            or result.get("result_kind") != "a_share_trend_buy_result"
            or result.get("status") != "COMPLETE" or result.get("mode") != "FORMAL"
            or result.get("production_eligible") is not True
            or result.get("selection_policy") != TOP1_POLICY
            or handoff.get("schema_version") != "trend_buy_handoff_v3"
            or handoff.get("status") != "COMPLETE" or handoff.get("shadow") is not False
            or handoff.get("selection_policy") != TOP1_POLICY
            or not isinstance(formal_sha, str) or not formal_sha
            or handoff.get("source_formal_blob_sha") != formal_sha
            or not result.get("run_id") or handoff.get("source_run_id") != result["run_id"]
            or not result.get("trade_date") or handoff.get("trade_date") != result["trade_date"]):
        raise ValueError("BASELINE_BUY_PAIR")

    def identity(row):
        if not isinstance(row, dict):
            raise ValueError("BASELINE_TOP1_IDENTITY")
        code = row.get("code")
        industry = row.get("industry_code")
        if (not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit()
                or not isinstance(industry, str) or not industry):
            raise ValueError("BASELINE_TOP1_IDENTITY")
        return {"code": code, "industry_code": industry}

    decisions = result.get("top1_decisions")
    groups = result.get("top1_by_industry")
    eligible = result.get("eligible")
    items = handoff.get("items")
    if (not all(isinstance(x, list) for x in (decisions, groups, eligible, items))
            or len(decisions) != len(groups)):
        raise ValueError("BASELINE_TOP1_SCOPE")
    rows, industries, codes = [], set(), set()
    for d, g in zip(decisions, groups):
        if not isinstance(d, dict) or not isinstance(g, dict):
            raise ValueError("BASELINE_TOP1_SCOPE")
        industry = d.get("industry_code")
        if (not isinstance(industry, str) or not industry or industry in industries
                or g.get("industry_code") != industry or type(d.get("monitoring_eligible")) is not bool):
            raise ValueError("BASELINE_TOP1_SCOPE")
        industries.add(industry)
        group_items = g.get("items")
        if d["monitoring_eligible"]:
            row = identity(d.get("candidate"))
            if (d.get("selection_status") != "COMPLETE" or d.get("candidate_status") != "ELIGIBLE"
                    or d.get("top1_code") != row["code"] or row["industry_code"] != industry
                    or row["code"] in codes or not isinstance(group_items, list)
                    or len(group_items) != 1 or identity(group_items[0]) != row):
                raise ValueError("BASELINE_TOP1_SCOPE")
            name = d["candidate"].get("industry_name")
            rows.append({**row, "industry_name": name if isinstance(name, str) and name else None})
            codes.add(row["code"])
        elif group_items != [] or d.get("candidate_status") == "ELIGIBLE":
            raise ValueError("BASELINE_TOP1_SCOPE")
    identities = [identity(x) for x in rows]
    if [identity(x) for x in eligible] != identities or [identity(x) for x in items] != identities:
        raise ValueError("BASELINE_TOP1_SCOPE")
    if any(x.get("rank") != i or x.get("trade_date") != result["trade_date"]
           for i, x in enumerate(items, 1)):
        raise ValueError("BASELINE_TOP1_SCOPE")
    return rows


def validate_items(handoff):
    if handoff.get("schema_version")=="trend_buy_handoff_v3":
        return _validate_v3(handoff)
    if handoff.get("schema_version")!="trend_buy_handoff_v2" or handoff.get("status")!="COMPLETE":
        raise ValueError("trend_handoff_invalid_envelope")
    if (handoff.get("shadow") is False and handoff.get("selection_policy") != TOP1_POLICY):
        raise ValueError("LEGACY_TOP5_HANDOFF_DISABLED")
    rows=handoff.get("items")
    if not isinstance(rows,list):
        raise ValueError("trend_handoff_items_invalid")
    seen=set()
    for i,item in enumerate(rows):
        code=str(item.get("code") or "")
        if len(code)!=6 or not code.isdigit() or code in seen:
            raise ValueError("trend_handoff_duplicate_or_invalid_code")
        seen.add(code)
        status,reason=item.get("status"),item.get("wait_reason")
        if status not in ("WAIT","READY"):
            raise ValueError("trend_handoff_invalid_status")
        if status=="READY" and reason is not None:
            raise ValueError("trend_handoff_ready_reason")
        if status=="READY" and item.get("market_state")!="趋势确认":
            raise ValueError("trend_handoff_ready_requires_confirmed_sector")
        if handoff.get("trade_date", "") >= "2026-10-27" and item.get("market_state")!="趋势确认":
            raise ValueError("formal_handoff_requires_confirmed_sw3")
        if status=="WAIT" and reason not in WAIT_REASONS:
            raise ValueError("trend_handoff_invalid_wait_reason")
        if item.get("rank")!=i+1:
            raise ValueError("trend_handoff_rank_mismatch")
        attention_rank=item.get("attention_rank")
        attention_judgement=item.get("attention_judgement")
        if ((attention_rank is None)!=(attention_judgement is None)
            or attention_rank is not None and
            (type(attention_rank) is not int or attention_rank<1 or attention_rank>5
             or not isinstance(attention_judgement,str) or not attention_judgement.strip())):
            raise ValueError("invalid_attention_annotation")
        if item.get("trade_date")!=handoff.get("trade_date"):
            raise ValueError("trend_handoff_date_mismatch")
        if not set(item).issubset(ALLOWED_ITEM_FIELDS):
            raise ValueError("invalid_handoff_item_fields")
        if status=="WAIT" and any(item.get(field) is not None for field in TRADE_PLAN_FIELDS):
            raise ValueError("wait_has_executable_trade_plan")
        zone=item.get("entry_zone")
        stop=item.get("invalidation_price")
        if zone is not None:
            if not isinstance(zone,list) or len(zone)!=2 or not all(positive(x) for x in zone) or zone[0]>zone[1]:
                raise ValueError("invalid_entry_zone")
            if not positive(item.get("max_entry_price")) or item["max_entry_price"]!=zone[1]:
                raise ValueError("invalid_entry_ceiling")
            if not positive(stop) or stop>=zone[0]:
                raise ValueError("invalid_structure_stop")
            if item.get("setup_type") not in SETUPS:
                raise ValueError("invalid_setup_type")
        if status=="READY" and (zone is None or not item.get("entry_trigger")
                                  or not isinstance(item.get("exit_plan"),dict)
                                  or not isinstance(item.get("invalidation_rule"),str)
                                  or not positive(item.get("initial_risk_pct"))):
            raise ValueError("ready_without_complete_trade_contract")
        if status=="WAIT":
            reference=item.get("watch_reference")
            if reference is not None:
                if not isinstance(reference,dict):
                    raise ValueError("invalid_watch_reference")
                trigger=reference.get("reference_trigger_price")
                if trigger is not None and not positive(trigger):
                    raise ValueError("invalid_watch_trigger")
                watch_zone=reference.get("reference_zone")
                if watch_zone is not None:
                    if (not isinstance(watch_zone,list) or len(watch_zone)!=2
                        or not all(positive(v) for v in watch_zone)
                        or watch_zone[0]>watch_zone[1]):
                        raise ValueError("invalid_watch_zone")
                    watch_stop=reference.get("invalidation_price")
                    if not positive(watch_stop) or watch_stop>=watch_zone[0]:
                        raise ValueError("invalid_watch_stop")
        elif item.get("watch_reference") is not None:
            raise ValueError("ready_cannot_have_watch_reference")
    return rows

def project(result, formal_sha, *, shadow=False):
    """Project validated v3; v2 retained only for historical/pre-cutover reads."""
    if result.get("schema_version")=="trend_buy_result_v3":
        return _project_v3(result,formal_sha,shadow)
    if result.get("schema_version")!="trend_buy_result_v2" or result.get("status")!="COMPLETE":
        raise ValueError("not_completed_trend_result")
    if result.get("production_eligible") is not True and not shadow:
        raise ValueError("shadow_model_not_promoted")
    if not formal_sha or not isinstance(formal_sha,str):
        raise ValueError("source_blob_sha_required")
    ready=result.get("ready") or []
    wait=result.get("wait") or []
    top1 = result.get("selection_policy") == TOP1_POLICY
    if not shadow and not top1:
        raise ValueError("LEGACY_TOP5_FORMAL_DISABLED_USE_MODEL_TOP1")
    if top1 and "top5_by_theme" in result:
        raise ValueError("AMBIGUOUS_LEGACY_TOP5_FIELD")
    groups=result.get("top1_by_industry" if top1 else "top5_by_theme")
    if not isinstance(groups,list):
        raise ValueError("missing_top1_by_industry" if top1 else "missing_dynamic_theme_top5")
    candidate_by_code={x["code"]:x for x in ready+wait}
    codes=[x["code"] for group in groups for x in group.get("items",[])]
    if len(codes)!=len(set(codes)) or any(code not in candidate_by_code for code in codes):
        raise ValueError("dynamic_theme_top5_duplicated_or_unresearched")
    if any(len(group.get("items",[]))>5 for group in groups):
        raise ValueError("dynamic_theme_top5_exceeds_five")
    if any(candidate_by_code[x["code"]].get("trend_name")!=group["trend_name"]
           for group in groups for x in group.get("items",[])):
        raise ValueError("dynamic_theme_top5_sector_mismatch")
    references={entry["code"]:entry.get("reference")
                for group in groups for entry in group.get("items",[])}
    attention={entry["code"]:(entry.get("attention_rank"),entry.get("attention_judgement"))
               for group in groups for entry in group.get("items",[])
               if "attention_rank" in entry or "attention_judgement" in entry}
    if top1:
        decisions = result.get("top1_decisions")
        if not isinstance(decisions, list):
            raise ValueError("missing_top1_decisions")
        industries = [d["industry_code"] for d in decisions]
        if len(industries) != len(set(industries)):
            raise ValueError("duplicate_top1_industry")
        allowed = [d["top1_code"] for d in decisions
                   if d["risk_status"] in ("READY", "WAIT")]
        if (codes != allowed or set(candidate_by_code) != set(allowed)
                or len(ready)+len(wait) != len(allowed)
                or [g.get("industry_code") for g in groups] != industries
                or any(len(g["items"]) > 1 for g in groups)):
            raise ValueError("top1_handoff_scope_mismatch")
        if any(candidate_by_code[d["top1_code"]].get("industry_code") != d["industry_code"]
               for d in decisions if d["top1_code"] in allowed):
            raise ValueError("top1_handoff_industry_mismatch")
    rows=[]
    for rank,code in enumerate(codes,1):
        x=candidate_by_code[code]
        row={k:x.get(k) for k in PROJECT_FIELDS}|{"rank":rank,"trade_date":result["trade_date"]}
        if code in attention:
            row["attention_rank"],row["attention_judgement"]=attention[code]
        if x["status"]=="WAIT":
            # Upstream may model a remote breakout scenario, but the official WAIT
            # handoff must only show an independently computed *watch* reference.
            # Do not re-label the watch's price/risk as an order or holding stop.
            row.update({field:None for field in TRADE_PLAN_FIELDS})
            row["watch_reference"]=references.get(code)
        rows.append(row)
    payload={
        "schema_version":"trend_buy_handoff_v2","status":"COMPLETE",
        "trade_date":result["trade_date"],
        "source_run_id":result.get("run_id"),
        "source_formal_blob_sha":formal_sha,
        "shadow":shadow,"items":rows
    }
    if top1:
        payload["selection_policy"]=TOP1_POLICY
    validate_items(payload)
    return payload

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--result",required=True)
    ap.add_argument("--result-blob-sha",required=True)
    ap.add_argument("--output",required=True)
    ap.add_argument("--shadow",action="store_true")
    args=ap.parse_args()
    inp=Path(args.result).resolve()
    out=Path(args.output).resolve()
    if inp==out:
        raise ValueError("input_and_output_must_differ")
    if not args.shadow and out.name!="trend_buy_handoff.json":
        raise ValueError("formal handoff filename mismatch")
    result=json.loads(inp.read_text(encoding="utf-8"))
    if not args.shadow and result.get("schema_version")!="trend_buy_result_v3":
        raise ValueError("LEGACY_RESULT_NOT_PUBLISHABLE")
    data=project(result,args.result_blob_sha,shadow=args.shadow)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"shadow":args.shadow,"trade_date":data["trade_date"],"count":len(data["items"])}))

if __name__=="__main__":
    main()
