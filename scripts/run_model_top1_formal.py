"""Sole production adapter: locked TOP1 and one price prediction, no trade plan."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
try:
    from . import research_model_top1 as model, trend_buy_handoff as handoff, freeze_trend_buy_fund_flow as funds
except ImportError:
    import research_model_top1 as model
    import trend_buy_handoff as handoff
    import freeze_trend_buy_fund_flow as funds

POLICY = handoff.TOP1_POLICY

def generate(admission_raw, research, structure, evidence, run_id, *, protected_decisions=None):
    evidence = model.normalize_evidence(admission_raw, evidence)
    day = research["trade_date"]
    model.require(evidence.get("as_of_date") == day and
                  evidence.get("explicit_no_prior_formal_or_archive_input") is True,
                  "FRESH_EVIDENCE_REQUIRED")
    reviews = evidence["reviews"]
    expected = {c["code"] for c in research["companies"]}
    model.require(len(reviews) == len(expected) and {c["code"] for c in reviews} == expected,
                  "FRESH_REVIEW_SCOPE_MISMATCH")
    for review in reviews:
        model.require(review.get("review_evidence_date") == day and
                      review.get("transmission") in model.TRANSMISSION and
                      model.nonempty(review.get("source_review")) and
                      model.nonempty(review.get("review_basis")), "INVALID_COMPANY_REVIEW")
        for s in review.get("source_materials", []):
            model.require(s.get("asof") == day and model.nonempty(s.get("published_at")) and
                          s["published_at"][:10] <= day and str(s.get("url", "")).startswith("https://"),
                          "INVALID_REVIEW_SOURCE")
    selections = evidence["top1_selection"]
    admission = json.loads(admission_raw)
    funds.validate_selections(admission, selections)
    result = model.run(admission_raw, research, structure, selections,
                       protected_decisions=protected_decisions)
    roster = {c["code"]:c for c in research["companies"]}
    groups, focus = [], []
    states = {"eligible":[], "excluded":[], "unverified":[]}
    admitted={g["industry_code"]:g for g in admission["industries"]}
    for item in result["items"]:
        industry, code = item["industry_code"], item["top1_code"]
        theme = (roster[item["candidate_codes"][0]]["trend_name"]
                 if item["candidate_codes"] else admitted[industry]["trend_name"])
        group={"trend_name":theme,"industry_code":industry,"items":[]}
        if code is not None:
            row=dict(item["candidate"])
            states[item["candidate_status"].lower()].append(row)
            if item["monitoring_eligible"]:
                group["items"].append(row)
                focus.append({"code":code,"industry_code":industry,"trend_name":theme,
                              "trade_date":day,"decision_reason":item["selection_reason"],
                              "not_buy_order":True})
        groups.append(group)
    out={"schema_version":"trend_buy_result_v3","result_kind":"a_share_trend_buy_result",
         "status":"COMPLETE","mode":"FORMAL","production_eligible":True,
         "selection_policy":POLICY,"prescreen_version":"CANONICAL","run_id":run_id,
         "trade_date":day,"structure_trade_date":day,"structure_contract":structure["contract_id"],
         "publication_audit":research["publication_audit"],
         "coverage":{"selected":len(roster),"judged":result["evaluated_count"],"complete":True,"groups":len(groups)},
         "summary":{k:len(v) for k,v in states.items()},
         "python_top5_by_industry":admission["industries"],"model_top1_selection":selections,
         "top1_decisions":result["items"],"company_reviews":reviews,
         "top1_by_industry":groups,"focus_watchlist":focus,**states}
    projected=handoff.project(out,"prepublish-validation")
    wanted=[x["top1_code"] for x in result["items"] if x["monitoring_eligible"]]
    model.require([x["code"] for x in projected["items"]]==wanted,"TOP1_HANDOFF_SCOPE_MISMATCH")
    return out

def main():
    p=argparse.ArgumentParser()
    for flag in ("admission","research","structure","evidence","output","run-id"):
        p.add_argument("--"+flag,required=True)
    p.add_argument("--previous", help="Actual prior formal result, used only to preserve locked recovery decisions")
    a=p.parse_args()
    read=lambda x:json.loads(Path(x).read_bytes())
    out=Path(a.output).resolve()
    model.require(out.name not in ("trend_buy_formal_result.json","trend_buy_handoff.json"),
                  "COMPUTATION_MUST_NOT_PUBLISH")
    raw=Path(a.admission).read_bytes()
    evidence=model.normalize_evidence(raw,read(a.evidence))
    protected={}
    if a.previous:
        try:
            from .trend_buy_revision import active_manual_request, validate_revision, same_session_result, retryable_groups
        except ImportError:
            from trend_buy_revision import active_manual_request, validate_revision, same_session_result, retryable_groups
        previous=read(a.previous)
        admission=json.loads(raw)
        day=admission["trade_date"]
        if same_session_result(previous,day):
            manual=active_manual_request(previous,day)
            validate_revision(previous,admission,evidence,manual_request=manual)
            if manual is None:
                model.require(previous.get("schema_version")=="trend_buy_result_v3",
                              "SAME_SESSION_CONTRACT_REQUIRES_AUTHORIZED_RERUN")
                retry=retryable_groups(previous,day)
                protected={d["industry_code"]:d for d in previous["top1_decisions"]
                           if d["industry_code"] not in retry}
    result=generate(raw,read(a.research),read(a.structure),evidence,a.run_id,protected_decisions=protected)
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")

if __name__=="__main__":
    main()
