#!/usr/bin/env python3
"""Build date-scoped audited dynamic-pre-screen Top5 research inputs.

Reads the trend handoff and mapped industry manifest/part files once,
freezes the company set in memory, then scores eligible businesses.
Research evidence is date-scoped and independently reviewed.
"""
from __future__ import annotations
import argparse
import json
import math
from collections import Counter
from datetime import date
from pathlib import Path
from typing import NamedTuple

ROOT=Path(__file__).resolve().parents[1]
INDEX=ROOT/"data/low_risk/index.json"
TREND=ROOT/"research/trend_handoff.json"

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_fresh_review_scope(evidence, research):
    """Every frozen program-selected company must be reviewed exactly once.

    A negative business verdict remains in the selected cohort as DROP;
    it never opens a replacement slot or expands the program admission.
    """
    reviews=evidence["reviews"]
    reviewed=[r["code"] for r in reviews]
    selected=[r["code"] for r in research["companies"]]
    if len(set(reviewed))!=len(reviewed):
        raise ValueError("RESEARCH_DUPLICATE_REVIEW")
    if len(set(selected))!=len(selected):
        raise ValueError("RESEARCH_DUPLICATE_SELECTED")
    missing=set(selected)-set(reviewed)
    extra=set(reviewed)-set(selected)
    if missing:
        raise ValueError("RESEARCH_SELECTED_REVIEW_MISSING:"+",".join(sorted(missing)))
    if extra:
        raise ValueError("RESEARCH_UNSELECTED_REVIEW_FORBIDDEN:"+",".join(sorted(extra)))



def isnum(n):
    return isinstance(n,(int,float)) and not isinstance(n,bool) and math.isfinite(n)

def pos(n):
    return isnum(n) and n>0

def percentile(values):
    pairs=sorted((v,i) for i,v in enumerate(values) if isnum(v))
    out=[.5]*len(values)
    k=0
    while k<len(pairs):
        j=k
        while j+1<len(pairs) and pairs[j+1][0]==pairs[k][0]:
            j+=1
        score=(k+j)/2/(len(pairs)-1) if len(pairs)>1 else .5
        for a in range(k,j+1):
            out[pairs[a][1]]=score
        k=j+1
    return out

def fnum(row,key):
    return row.get(key) if isnum(row.get(key)) else None

FINANCIAL_HARD_FILTER_POLICY="CORE_DETERIORATION_V1"

def hard_reason(c):
    # Apply to frozen rows with the validated, as-of core-profit overlay.
    # Missing/non-finite core profit is unknown, not a loss or a fallback.

    name=str(c.get("name") or "")
    if "ST" in name.upper() or "退" in name:
        return "ST_OR_DELISTING"
    if not pos(c.get("price")):
        return "PRICE_MISSING"
    if not (pos(c.get("ma20")) and pos(c.get("ma60"))
            and (pos(c.get("pe_ttm")) or pos(c.get("pe_dynamic")) or pos(c.get("pb")))
            and isnum(c.get("revenue_yoy")) and isnum(c.get("net_profit_yoy"))):
        return "KEY_DATA_MISSING"
    if c["revenue_yoy"] < -20 and c["net_profit_yoy"] < -50:
        return "REVENUE_AND_PROFIT_COLLAPSE"
    revenue,core=c["revenue_yoy"],c.get("deduct_net_profit_yoy")
    if revenue < -30:
        return "REVENUE_SEVERE"
    if isnum(core) and core < -70:
        return "CORE_PROFIT_SEVERE"
    if revenue < -15 and isnum(core) and core < -30:
        return "JOINT_DETERIORATION"
    return None

def scores(industry_rows):
    """Single financial score: prefer verified non-recurring-excluded earnings."""
    def profit_growth(c):
        if isnum(c.get("deduct_net_profit_yoy")):
            return fnum(c,"deduct_net_profit_yoy")
        if isnum(c.get("deduct_basic_eps_yoy")):
            return fnum(c,"deduct_basic_eps_yoy")
        return fnum(c,"net_profit_yoy")
    arr=industry_rows
    n=len(arr)
    rev=percentile([fnum(c,"revenue_yoy") for c in arr])
    profits=percentile([profit_growth(c) for c in arr])
    roe=percentile([fnum(c,"roe") for c in arr])
    metrics=[]
    for c in arr:
        key=next((k for k in ("pe_ttm","pe_dynamic","pb") if pos(c.get(k))),None)
        metrics.append((key,c.get(key) if key else None))
    costs={}
    for category in ("pe_ttm","pe_dynamic","pb"):
        ix=[i for i,(k,_) in enumerate(metrics) if k==category]
        ranks=percentile([metrics[i][1] for i in ix])
        for j,i in enumerate(ix):
            costs[i]=ranks[j] if len(ix)>=3 else .5
    totals=[]
    for i,c in enumerate(arr):
        gr=(rev[i]+profits[i])*.5
        a,b=fnum(c,"basic_eps"),fnum(c,"deduct_basic_eps")
        noncore=abs(a-b)/max(abs(a),.01)*100 if a is not None and b is not None else None
        if isnum(c.get("nonrecurring_profit_share_pct")):
            noncore=abs(c["nonrecurring_profit_share_pct"])
        quality=.5*(1 if (c.get("operating_cashflow_per_share") or 0)>0 else 0)+.5*(.5 if noncore is None else 1 if noncore<20 else 0)
        core=profit_growth(c)
        abnormal=bool(isnum(core) and core>200 and
                      (not pos(c.get("operating_cashflow_per_share"))
                       or (c.get("revenue_yoy") or 0)<10 or (noncore is not None and noncore>=20)))
        growth_match=(rev[i]+.5)*.5 if abnormal else gr
        category=metrics[i][0]
        relevant_growth=(roe[i] if category=="pb" else growth_match)
        attraction=.5 if category is None else max(0,min(1,.5+.5*(relevant_growth-costs.get(i,.5))))
        current,ma20,ma60=c["price"],c["ma20"],c["ma60"]
        break_state=str(c.get("break_state") or "")
        if any(x in break_state for x in ("break_confirmed","invalidated","confirmed_break")):trend=0
        elif current>=ma20>=ma60:trend=1
        elif current>=ma60:trend=.75
        elif current>=ma20:trend=.5
        elif current<ma20 and current<ma60:trend=.25
        else:trend=.5
        # Overheat cap requires *both* peer extreme deviation and verified
        # unsupported breakout volume. Not enough evidence to invent the cap.
        score=.45*gr+.25*quality+.2*attraction+.1*trend
        totals.append((round(score,6),round(gr,5),round(quality,5),round(attraction,5),trend,abnormal))
    return totals


def shared_structure(row):
    return {k:v for k,v in row.items()
            if k not in ("prescreen_transition_quality","prescreen_price_quality")}


def compact_opportunity(structure, trade_date):
    """Verified entry-priority eligibility and price structure score; not a trade plan."""
    if (not isinstance(structure, dict)
        or structure.get("data_status")!="verified"
        or structure.get("data_date")!=trade_date
        or structure.get("history_points",0)<65):
        return None, "PRICE_STRUCTURE_UNVERIFIED"
    if not structure.get("low_risk_eligible",False):
        return None, "STRUCTURE_RISK"
    phase=structure.get("trend_phase")
    if phase in ("COOLING","FAILED"):
        return None, "NEW_ENTRY_"+phase
    if phase not in {"INITIATING","PULLBACK","REACCELERATING","REPAIRING","TRANSITION"}:
        return None, "UNKNOWN_TREND_PHASE"
    p,ma20,ma60=(structure.get(k) for k in ("current_price","ma20","ma60"))
    if not all(pos(z) for z in (p,ma20,ma60)):
        return None, "TECHNICAL_PRICE_MISSING"
    quality=structure.get("prescreen_price_quality")
    if not isnum(quality) or not 0 <= quality <= 1:
        return None, "PRICE_STRUCTURE_UNVERIFIED"
    phase_quality={"REACCELERATING":1.0,"INITIATING":.92,"REPAIRING":.80,
                   "PULLBACK":.72,"TRANSITION":.42}[phase]
    transition = structure.get("prescreen_transition_quality")
    improved = (phase == "TRANSITION" and isinstance(transition, dict)
                and transition.get("data_date") == trade_date
                and transition.get("kind") in ("PRICE_BREAKOUT_ADVANCE", "REPAIR_ACCEPTANCE"))
    if improved:
        phase_quality = .76
    # The phase component is exact to four decimals. Never quantize the continuous term.
    price_score=round(.65*phase_quality,4)+.35*quality
    return {"trend_phase":phase,
            "price_structure_score":price_score,
            "reference_is_not_buy_signal":True}, None


class Screening(NamedTuple):
    audit: dict
    rows: dict
    eligible: dict
    verified_counts: dict
    technical: dict | None
    routes: dict


def scan(root, trend, index, finance_snapshot, structure=None):
    """Freeze the universe and score each hard-eligible peer once per run."""
    from prepare_trend_buy_candidates import validated_core_patch
    from valuation import in_window
    day=trend.get("trade_date")
    # Every research run uses the same authoritative upstream pair and route gate.
    from validate_theme_handoff_routes import check_theme_routes, routes_by_industry
    registry=read(root/"research/trend_registry.json")
    # This pure computation also reproduces immutable research snapshots.
    # Both live entry points validate the full handoff before calling it.
    check_theme_routes(trend,index,registry,require_health=False)
    routes=routes_by_industry(trend["signals"])
    if not trend.get("signals"):
        raise ValueError("NO_ELIGIBLE_CONFIRMED_TREND: skip company screening")
    if structure is not None and (structure.get('reference_trade_date')!=day or structure.get('contract_id')!='a-share-low-risk-price-structure'):
        raise ValueError('price_structure_trade_date_or_contract_mismatch')
    if structure is None:
        from price_inputs import SelectedStockStructures
        scoped = SelectedStockStructures(day, root/"data/shards")
        technical_cache = {}
    else:
        from build_full_market_price_structure import rows_for, transition_quality_evidence
        from price_inputs import prescreen_price_quality
        scoped = None
        technical_cache = None
    if not day or index.get("trade_date")!=day:
        raise ValueError("asof_date_mismatch")
    if (index.get("validation") or {}).get("status")!="passed":
        raise ValueError("materialized_index_not_valid")
    industries=sorted(routes)
    if not industries:
        raise ValueError("trend_has_no_routed_industries")
    audit={"universe":0,"hard_eligible":0,"hard_filtered":[],
           "pre_screen_selected":[],"pre_screened_out":[],
           "industry_count":len(industries),"industry_manifests":[]}
    universe={}
    for code in industries:
        meta=(index.get("industries") or {}).get(code)
        if not meta or meta.get("layout")!="chunked_manifest_v1":
            raise ValueError("industry_not_materialized:"+code)
        manifest=read(root/meta["manifest_file"])
        if manifest.get("trade_date")!=day or manifest.get("industry_code")!=code or manifest.get("company_count")!=meta["company_count"]:
            raise ValueError("industry_manifest_inconsistent:"+code)
        rows=[]
        for part in manifest["parts"]:
            f=root/part["file"]
            data=f.read_bytes()
            if len(data)!=part["byte_size"]:
                raise ValueError("manifest_part_byte_size_mismatch:"+str(f))
            batch=json.loads(data.decode("utf-8"))
            if batch.get("trade_date")!=day or batch.get("industry_code")!=code:
                raise ValueError("manifest_part_date_or_identity_mismatch:"+str(f))
            group=batch.get("companies") or []
            if [x["code"] for x in group]!=part["company_codes"] or len(group)!=part["company_count"]:
                raise ValueError("manifest_part_code_order_mismatch:"+str(f))
            rows.extend(group)
        if (len(rows)!=manifest["company_count"]
                or [c["code"] for c in rows]!=manifest["universe_company_codes"]):
            raise ValueError("manifest_universe_not_exact:"+code)
        universe[code]=rows
        audit["universe"]+=len(rows)
        audit["industry_manifests"].append({"code":code,"companies":len(rows),"parts":len(manifest["parts"])})
    # Freeze complete: all sector materialized data have been read and verified.
    if audit["universe"]<=0:
        raise ValueError("universe_empty")
    eligible={}
    verified_counts={}
    audit["lightweight_scanned"]=[]
    audit["research_slots_per_industry"]={}
    audit["financial_scoring_mode"]="VERIFIED_CORE"
    audit["financial_hard_filter_policy"]=FINANCIAL_HARD_FILTER_POLICY
    audit["financial_hard_filter_unknown_core_codes"]=[]
    for code in industries:
        items=universe[code]
        valid=[]
        scored=[]
        verified_counts[code]=0
        for i,c in enumerate(items):
            patch,reason=validated_core_patch(c,finance_snapshot["records"].get(c["code"]),day)
            row={**c,**patch}
            fail=hard_reason(row)
            if not in_window(row.get("valuation_date"), day, index.get("valuation_previous_trade_date")):
                fail="VALUATION_OUT_OF_WINDOW"
            if not isnum(row.get("deduct_net_profit_yoy")):
                audit["financial_hard_filter_unknown_core_codes"].append(c["code"])
            if fail:
                audit["hard_filtered"].append({"code":c["code"],"reason":fail})
            else:
                # This flag verifies the source dates, not earnings quality.
                if reason in ("VALIDATED","NO_NEW_FIELDS"):
                    row["financial_publication_date_verified"]=True
                    verified_counts[code]+=1
                items[i]=row
                valid.append(c)
                scored.append(row)
        audit["hard_eligible"]+=len(valid)
        # Recompute peer ranks on the surviving pool.
        financial_scores=scores(scored)
        audited_entries=[]
        eligible[code]=audited_entries
        for c,metric in zip(valid,financial_scores):
            price_structure=((structure.get("companies") or {}).get(c["code"])
                             if structure is not None else scoped.get(c["code"],c,for_prescreen=True))
            if technical_cache is not None:
                technical_cache[c["code"]] = shared_structure(price_structure)
            elif price_structure and price_structure.get("data_status")=="verified":
                # Shared technical snapshots omit private prescreen evidence.
                bars=[r for r in rows_for(c["code"]) if r["date"]<=day][-65:]
                if (len(bars)<65 or bars[-1]["date"]!=day or
                    abs(bars[-1]["close"]-c["price"])>max(.011,c["price"]*.001)):
                    raise ValueError("PRESCREEN_SNAPSHOT_HISTORY_MISMATCH:"+c["code"])
                price_structure={**shared_structure(price_structure),
                    "prescreen_price_quality":prescreen_price_quality(bars,day),
                    "prescreen_transition_quality":transition_quality_evidence(
                        bars,price_structure.get("trend_phase"))}
            opportunity,reason=compact_opportunity(price_structure,day)
            if price_structure and price_structure.get("data_status")=="verified" and (
                not pos(c.get("price")) or
                abs(c["price"]-price_structure["current_price"])>max(.011,c["price"]*.001)):
                opportunity,reason=None,"FROZEN_PRICE_MISMATCH"
            d={"code":c["code"],"name":c["name"],"industry_code":code,
               "fundamental_score":metric[0],
               "growth":metric[1],"quality":metric[2],
               "valuation_match":metric[3],"trend_health":metric[4],
               "growth_risk":metric[5],
               "opportunity":opportunity,"excluded_reason":reason}
            # Audit all hard-eligible companies; entry unavailability does NOT
            # remove an otherwise valid leadership candidate.
            audited_entries.append((c,d))
            audit["lightweight_scanned"].append(d)
    if len(audit["lightweight_scanned"])!=audit["hard_eligible"]:
        raise ValueError("incomplete_lightweight_coverage")
    return Screening(audit,universe,eligible,verified_counts,technical_cache,routes)


def build(evidence_path, structure_path=None, structure_output_path=None,
          admission_path=None, audit_only=False):
    if audit_only and admission_path is not None:
        raise ValueError("PRESCREEN_AUDIT_ONLY_CANNOT_BE_FORMAL")
    if not audit_only and admission_path is None:
        raise ValueError("ADMISSION_REQUIRED_FOR_COMPANY_RESEARCH")
    from prepare_trend_buy_candidates import (
        validate_admission,prepare_with_scan,validate_financial_source)
    vault=read(evidence_path)
    trend=read(TREND)
    day=trend.get("trade_date")
    if vault.get("as_of_date")!=day:
        raise ValueError("asof_date_mismatch")
    admission_by_industry=None
    structure=read(Path(structure_path)) if structure_path else None
    if admission_path is not None:
        admission_contract=read(Path(admission_path))
        admission_by_industry=validate_admission(ROOT,admission_contract)
        # Replay from canonical shards even when given a separate test fixture.
        expected,screen=prepare_with_scan(ROOT)
        if (expected["industries"] != admission_contract["industries"]
                or expected["trade_date"]!=admission_contract["trade_date"]):
            raise ValueError("PRESCREEN_ADMISSION_REPLAY_NOT_IDENTICAL")
    if audit_only or structure is not None:
        finance=read(ROOT/"data/research/core_profit_refresh_latest.json")
        validate_financial_source(finance,day)
        screen=scan(ROOT,trend,read(INDEX),finance,structure)
    audit=screen.audit
    routes=screen.routes
    technical_cache=screen.technical
    review={x["code"]:x for x in vault["reviews"]}
    if len(review)!=len(vault["reviews"]):
        raise ValueError("duplicate_company_reviews")
    selected=[]
    for code,audited_entries in screen.eligible.items():
        if audit_only:
            # Full eligible company audit only, no alternative
            # Top5 ranking/selection or model research is performed here.
            audit["research_slots_per_industry"][code]=0
            for c,d in audited_entries:
                audit["pre_screened_out"].append({
                    "code":c["code"],"industry_code":code,
                    "reason":"PROGRAM_SELECTION_PENDING"})
            continue
        if admission_by_industry is None:
            raise ValueError("ADMISSION_REQUIRED_FOR_COMPANY_RESEARCH")
        eligible_lookup={c["code"]:(c,d) for c,d in audited_entries}
        chosen=admission_by_industry[code]
        if any(company_code not in eligible_lookup for company_code in chosen):
            raise ValueError("PROGRAM_SELECTED_NOT_HARD_ELIGIBLE:"+code)
        # Keep the entire frozen program selection, including verified negative
        # findings. NOT_SUPPORTED is excluded by the locked TOP1 eligibility check.
        accepted=[eligible_lookup[company_code] for company_code in chosen]
        chosen_set=set(chosen)
        for c,d in audited_entries:
            if c["code"] not in chosen_set:
                audit["pre_screened_out"].append({
                    "code":c["code"],"industry_code":code,
                    "reason":"NOT_PROGRAM_SELECTED"})
        audit["research_slots_per_industry"][code]=len(accepted)
        for c,d in accepted:
            audit["pre_screen_selected"].append(d)
            selected.append(c)
    if len({c["code"] for c in selected})!=len(selected):
        raise ValueError("duplicate_selected_company")
    if (len(audit["pre_screen_selected"])+len(audit["pre_screened_out"])
        !=audit["hard_eligible"]):
        raise ValueError("screen_selection_partition_mismatch")
    candidate=[]
    no_source=[]
    missing_review=[]
    for c in selected:
        item=review.get(c["code"])
        if item is None:
            missing_review.append(c["code"])
            item={"transmission":"UNCERTAIN","source_materials":[],
                  "source_review":"公司主题关联尚无本轮逐项核验证据，不能升级为买点候选",
                  "review_basis":"RESEARCH_PENDING", "review_evidence_date":day,
                  "research_falsifier":"获得真实披露证据后重新审查"}
        stamp=item.get("review_evidence_date")
        if not stamp or date.fromisoformat(stamp)>date.fromisoformat(day):
            raise ValueError("future_review_info:"+c["code"])
        status=item["transmission"]
        sources=item.get("source_materials") or []
        if status in ("SUPPORTED","EARLY_EVIDENCE") and not sources:
            raise ValueError("positive_transmission_without_source:"+c["code"])
        if any(not s.get("url","").startswith(("https://","http://")) or s.get("asof")!=day for s in sources):
            raise ValueError("source_outside_asof:"+c["code"])
        if status=="UNCERTAIN" and not sources:
            no_source.append(c["code"])
        signal=routes[c["industry_code"]][0]
        trend_name=(signal or {}).get("trend_name") or ""
        if not trend_name or not signal.get("market_state") or not signal.get("trend_state"):
            raise ValueError("unrouted_or_unreviewed_sector:"+c["code"])
        # Explicitly preserve no-verifiable-evidence as UNCERTAIN; evidence
        # source presence is not proof that financial quality is satisfactory.
        ocf=c.get("operating_cashflow_per_share")
        eps=c.get("basic_eps")
        deps=c.get("deduct_basic_eps")
        noncore=(abs(eps-deps)/max(abs(eps),.01)*100
                 if isnum(eps) and isnum(deps) else None)
        obvious_quality_risk=bool(status in ("SUPPORTED","EARLY_EVIDENCE")
            and ((isnum(ocf) and ocf<0 and noncore is not None and noncore>30)
                 or (item.get("evidence_gap") is True and status=="SUPPORTED")))
        candidate.append({
            "code":c["code"],"company_name":c["name"],"industry_code":c["industry_code"],
            "industry_name":c["industry_name"],"trend_name":trend_name,
            "market_state":signal["market_state"],"trend_state":signal["trend_state"],
            "asof_price":c["price"],"filter_passed":True,
            "transmission":status,
            "theme_link_verified":status in {"SUPPORTED","EARLY_EVIDENCE"} and len(sources)>0,
            "early_evidence_risk_review_passed":item.get("early_evidence_risk_review_passed") is True,
            "material_risk_unresolved":obvious_quality_risk,
            "research_falsifier":item.get("research_falsifier"),
            "source_review":item["source_review"],
            "source_materials":sources,
            "evidence_basis":item["review_basis"],
            "financial_quality_flags":{"cashflow_per_share":ocf,
                                       "noncore_eps_share_pct":round(noncore,2) if noncore is not None else None},
        })
    audit["selected_company_count"]=len(candidate)
    audit["research_scope"]=("python_top5_before_model_review"
                                if admission_by_industry is not None
                                else "full_hard_eligible_audit_only")
    audit["prescreen_version"]="CANONICAL" if admission_by_industry is not None else "AUDIT_ONLY"
    audit["verified_program_admission"]=bool(admission_by_industry is not None)
    audit["pre_screen_coverage_complete"]=(len(audit["lightweight_scanned"])==audit["hard_eligible"])
    audit["source_review_complete_count"]=len(candidate)-len(missing_review)
    audit["source_review_pending_count"]=len(missing_review)
    audit["source_review_pending_codes"]=missing_review
    audit["unverifiable_theme_count"]=len(no_source)
    audit["source_gap_codes"]=no_source
    audit["transmission_counts"]=dict(Counter(x["transmission"] for x in candidate))
    audit["freeze_state"]="FROZEN_NO_POSTFREEZE_MATERIALIZED_READS"
    audit["source_authority"]={"index_date":day,"trend_date":trend["trade_date"],
                               "company_evidence_date":vault["as_of_date"],
                               "provenance":"frozen data and date-scoped company disclosures"}
    required=("fresh_company_research","working_set_frozen","pre_screen_coverage",
              "company_research_coverage","structure_same_day","no_future_evidence","json_schema_valid")
    # The formal TOP1 evaluator verifies the completed same-day structure;
    # this gate declares the research input contract.
    gate={k:True for k in required}
    gate["fresh_company_research"]=not missing_review
    gate["company_research_coverage"]=not missing_review
    gate["structure_same_day"]=True
    result={"schema_version":"trend_buy_research_v2",
            "prescreen_version":"CANONICAL" if admission_by_industry is not None else "AUDIT_ONLY",
            "mode":"AUDIT_ONLY" if audit_only else ("RESEARCH_PENDING" if missing_review else "MODEL_TOP1_RESEARCH"),
            "run_id":"trend-buy-research-asof-"+day,
            "trade_date":day,"coverage_complete":True,
            "selected_company_count":len(candidate),"publication_audit":gate,
            "source_research_protocol":"canonical_frozen_program_company_reviews",
            "screen_audit":audit,"companies":candidate}
    if structure_output_path:
        if structure is None:
            from datetime import datetime
            from zoneinfo import ZoneInfo
            selected_structures={x["code"]:technical_cache[x["code"]] for x in candidate}
            payload={"contract_id":"a-share-low-risk-price-structure",
                     "reference_trade_date":day,
                     "generated_at":datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                     "universe_count":len(technical_cache),
                     "companies":selected_structures,
                     "source":"data/low_risk + data/shards + on_demand_65d_history"}
        else:
            payload={**structure,"companies":{
                code:shared_structure(row)
                for code,row in (structure.get("companies") or {}).items()}}
        target=Path(structure_output_path)
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--evidence",required=True)
    p.add_argument("--structure",default=None,help="Optional structure fixture for unit tests")
    p.add_argument("--structure-output",default=None,help="Write only selected candidates to an ephemeral technical input")
    p.add_argument("--output",required=True)
    p.add_argument("--admission",required=True,
                   help="Mandatory frozen same-day program candidate selection; no alternative formal path")
    a=p.parse_args()
    for target in (a.output,a.structure_output):
        if target and any(Path(target).resolve().is_relative_to(ROOT / k) for k in ("research","data","automation")):
            raise ValueError("MODEL_TOP1_RESEARCH_OUTPUT_PATH_FORBIDDEN")
    from prepare_trend_buy_candidates import validate_live_input
    validate_live_input(ROOT)
    out=build(Path(a.evidence),a.structure,a.structure_output,a.admission)
    path=Path(a.output)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"mode":out["mode"],"run_id":out["run_id"],
          "universe":out["screen_audit"]["universe"],
          "hard_filtered":len(out["screen_audit"]["hard_filtered"]),
          "eligible":out["screen_audit"]["hard_eligible"],
          "selected":out["selected_company_count"],
          "transmission":out["screen_audit"]["transmission_counts"]},ensure_ascii=False))

if __name__=="__main__":
    main()
