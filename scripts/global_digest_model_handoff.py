"""Build one bounded model input with explicit gaps; research use only.

The consumer receives evidence, not executable external instructions. This
does not certify news significance or publication. A paired session review
must match the exact source snapshot and cutoff.
"""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
from global_digest_source_probe import YAHOO, PUBLIC_COMMODITIES
from global_digest_snapshot_research import stamp

def digest(data):
    return hashlib.sha256(data).hexdigest()

def build(snapshot,review,run_id,snapshot_sha,review_sha):
    if snapshot.get("mode")!="RESEARCH_ONLY" or review.get("mode")!="RESEARCH_ONLY":
        raise ValueError("RESEARCH_PAIR_REQUIRED")
    if not run_id or not isinstance(run_id,str):
        raise ValueError("RUN_ID_REQUIRED")
    if review.get("input_snapshot_sha256")!=snapshot_sha:
        raise ValueError("SNAPSHOT_DIGEST_MISMATCH")
    if snapshot.get("cutoff_at")!=review.get("cutoff_at"):
        raise ValueError("CUTOFF_PAIR_MISMATCH")
    if set(snapshot["market_candidates"])!=set(YAHOO) or set(review["market_checks"])!=set(YAHOO):
        raise ValueError("UNIVERSE_MISMATCH")
    cutoff=stamp(snapshot["cutoff_at"])
    if stamp(snapshot["probe_finished_at"])>cutoff:
        # The live research handoff is not a historical reconstruction.
        raise ValueError("AFTER_CUTOFF_CAPTURE")
    data={}; gaps=[]
    for key in YAHOO:
        s=snapshot["market_candidates"][key]; r=review["market_checks"][key]
        if s.get("status")!="CANDIDATE_ONLY" or r.get("state")!="SESSION_DATE_MATCH":
            gap={"module":"markets","key":key,"reason":r.get("blockers",["NO_VALID_CANDIDATE"])}
            if key in PUBLIC_COMMODITIES:
                gap["required_identity"]={"symbol":YAHOO[key][0],"instrument_type":YAHOO[key][1],"currency":YAHOO[key][3],"unit":YAHOO[key][4]}
                gap["preferred_source"]=PUBLIC_COMMODITIES[key][0]
                if key in ("gold","silver"):
                    gap["permitted_reference"]="Sina London spot-linked CFD, label source and quote time; not a futures contract or official fixing."
                gap["alternate_sources"]=["https://www.lme.com/en/Market-data/Reports-and-data/LME-Official-Prices","https://www.lme.com/en/market-data/reports-and-data/lme-closing-prices"] if key=="copper" else []
            if s.get("status")=="CANDIDATE_ONLY":
                gap["unverified_candidate"]=s["selected"]
            gaps.append(gap)
            continue
        q=s["selected"]
        if q["price"]!=r["price"] or q["trade_date"]!=r["session"]["expected_trade_date"] or r["session"]["cutoff_at"]!=snapshot["cutoff_at"]:
            raise ValueError("MARKET_PAIR_MISMATCH:"+key)
        if r.get("blockers"):
            gaps.append({"module":"markets","key":key,"reason":r["blockers"],"unverified_candidate":q,"independent_close":s.get("independent_close",[])})
            continue
        data[key]={"market_id":key,"price":q["price"],"trade_date":q["trade_date"],"unit":q["unit"],
                   "provider_symbol":q["provider_symbol"],"provider_name":q["provider_name"],
                   "contract_month":q.get("contract_month"),"quote_type":r["close_evidence"],
                   "change_pct_candidate":r["change_pct_candidate"],"source_url":q["source"],
                   "observed_at":q["observed_at"],"calendar":r["session"],"corroboration":r["corroboration"],
                   "independent_close":s.get("independent_close",[]),"quality":"MECHANICALLY_CHECKED_RESEARCH"}
    hot=snapshot.get("domestic_hotlist_candidates") or {}
    domestic=[]
    for platform,items in hot.get("items",{}).items():
        if hot.get("observed_by_cutoff"):
            domestic.extend({"platform":platform,**x,"source":hot["source"],"observed_at":hot["observed_at"],
                             "discussion_verified":False} for x in items)
    for extra in snapshot.get("supplemental_domestic_candidates",[]):
        if not extra.get("observed_by_cutoff"): continue
        if extra["name"]=="weibo_direct":
            domestic.extend({"platform":"weibo",**x,"source":extra["source"],"observed_at":extra["observed_at"],"discussion_verified":False}
                            for x in extra["data"].get("items",{}).get("weibo",[]))
        elif extra["name"]=="baidu_hot_fallback":
            domestic.extend({"platform":"baidu",**x,"source":extra["source"],"observed_at":extra["observed_at"],"discussion_verified":False}
                            for x in extra["data"].get("items",[]))
    if not domestic: gaps.append({"module":"society_cn","reason":["NO_DOMESTIC_CANDIDATES"]})
    feeds=snapshot.get("rss_candidates",[])
    # Unknown publication times remain discovery clues, never period evidence.
    eligible=[x for x in feeds if x.get("within_window_candidate") and stamp(x["observed_at"])<=cutoff]
    clues=[x for x in feeds if not x.get("within_window_candidate") and stamp(x["observed_at"])<=cutoff]
    # Coverage counts are discovery diagnostics, not editorial quotas or
    # evidence that the corresponding domestic/international scan is done.
    directions=("macro_cn","macro_intl","tech_cn","tech_intl","society_cn","society_intl")
    platform_counts={k:sum(x.get("platform")==k for x in domestic) for k in ("weibo","zhihu","baidu")}
    source_status=snapshot.get("discovery_source_status",[])
    discovery_coverage={k:{"window_candidates":sum(x.get("discovery_scope")==k for x in eligible),
                           "other_clues":sum(x.get("discovery_scope")==k for x in clues),
                           "sources":[x for x in source_status if x["scope"]==k],
                           "model_scan_required":True} for k in directions}
    discovery_coverage["society_cn"]["platform_candidates"]=platform_counts
    for platform in ("weibo","zhihu"):
        if not platform_counts[platform]:
            gaps.append({"module":"society_cn","key":platform,"reason":["PLATFORM_CANDIDATES_MISSING_MODEL_FALLBACK_REQUIRED"]})
    discovery_coverage["society_intl"]["model_platform_scan"]=["X","Reddit"]
    for k in directions:
        if not discovery_coverage[k]["window_candidates"] and not (k=="society_cn" and domestic):
            gaps.append({"module":k,"reason":["NO_DATED_FEED_CANDIDATES_DO_NOT_ASSUME_NO_NEWS"]})
    schedule=[x for x in snapshot.get("upcoming_schedule_candidates",[])+snapshot.get("date_only_schedule_candidates",[]) if x.get("observed_by_cutoff")]
    schedule_status={r["name"]:r["status"] for r in snapshot.get("calendar_sources",[])}
    for name in ("nbs_annual_schedule","customs_annual_schedule","fed_meeting_calendar"):
        if schedule_status.get(name)!="PROBE_OK":
            gaps.append({"module":"calendar","key":name,"reason":["SCHEDULE_SOURCE_FAILED_OR_MISSING"]})
    if not any(k.startswith("bls_official_mirror_") and v=="PROBE_OK" for k,v in schedule_status.items()):
        gaps.append({"module":"calendar","key":"bls","reason":["SCHEDULE_SOURCE_FAILED_OR_MISSING"]})
    # Human/model review remains explicitly separate from mechanical checks.
    research_tasks=[
        "市场：仅针对market_gaps或异常日期、具体期货口径进行可信来源补查，不重复搜索机械校验通过的常规价格；模型不得自行填补价格。黄金/白银优先采用明确标注的新浪伦敦金银现货关联CFD参考报价，失败再补查XAU/USD、XAG/USD纯现货，不混用不同来源涨跌幅，不能称为官方现货定盘；核验报价时间、最近有效交易时段及前一参考价的涨跌幅，不将北京时间跨午夜的自然日期直接作为交易日。铜必须为LME三个月期铜美元/公吨，不得采用COMEX替代；对日期型报价核验最新有效交易日、报价系列及同口径涨跌幅，不假造收盘时间。核验交易所临时调整或异常交易日，任何冲突保持阻断。",
        "宏观、科技分别完成中国和国际四个方向的独立扫描：宏观补查政策、贸易、就业消费、住房、产业及国际经济；科技补查AI/Agent、芯片算力、机器人、科研能源及消费科技、实用工具。不以央行公告、单一消费科技媒体或候选总数当覆盖；某一侧明显偏少就定向补查，不设置强制条数。RSS仅供发现，未知发布时间线索须读原文核实。",
        "社会：中国及国际分别实际扫描。微博缺失要按缺口补查现有入口，百度不能冒称微博；国际实际查看X、Reddit可读话题，不以Google Trends或媒体新闻代替。热榜是线索，读具体原帖、讨论或报道，收录真实、有启发或趣味性的生活文化、教育就业及公共事件；不局限重大新闻，不凭标题虚构公众观点。若明显偏少先补查对应主题及地区，确无新增才结束。",
        "日程：中国与国际分别核验最新调整和必要的其他重要事件，日期精度保持，不猜测时刻；不把无重要新增当采集失败。",
        "只生成通过正式协议门槛的五栏目日报；当前研究文件始终禁止正式发布。"
    ]
    return {"schema_version":1,"mode":"RESEARCH_ONLY","run_id":run_id,"cutoff_at":snapshot["cutoff_at"],
            "input_hashes":{"snapshot_sha256":snapshot_sha,"session_review_sha256":review_sha},
            "market_mechanical_count":len(data),"required_markets":len(YAHOO),"markets":data,
            "gaps":gaps,"domestic_topic_candidates":domestic,"current_window_feed_candidates":eligible,
            "unverified_feed_clues":clues,"discovery_coverage":discovery_coverage,"calendar_candidates":schedule,"calendar_source_status":schedule_status,
            "model_tasks":research_tasks,"model_review_complete":False,"production_ready":False,
            "publication_gate":"BLOCKED_RESEARCH_ONLY"}

def self_test():
    cut="2026-12-06T07:45:00+08:00"
    s={"mode":"RESEARCH_ONLY","cutoff_at":cut,"probe_finished_at":cut,"market_candidates":{k:{"status":"MISSING_OR_CONFLICT"} for k in YAHOO}}
    r={"mode":"RESEARCH_ONLY","cutoff_at":cut,"input_snapshot_sha256":"a","market_checks":{k:{"state":"MISSING"} for k in YAHOO}}
    h=build(s,r,"fixture","a","b")
    assert h["market_mechanical_count"]==0 and len([g for g in h["gaps"] if g["module"]=="markets"])==15
    assert h["publication_gate"]=="BLOCKED_RESEARCH_ONLY"
    for field,value in (("cutoff_at","2026-12-06T19:45:00+08:00"),("mode","FORMAL"),("input_snapshot_sha256","wrong")):
        wrong=copy.deepcopy(r);wrong[field]=value
        try: build(s,wrong,"fixture","a","b")
        except ValueError: pass
        else: raise AssertionError("bad pair accepted")
    late=copy.deepcopy(s);late["probe_finished_at"]="2026-12-06T07:46:00+08:00"
    try: build(late,r,"fixture","a","b")
    except ValueError: pass
    else: raise AssertionError("after-cutoff capture accepted")
    # Every usable but unverified quote travels with its gap; no second
    # discovery pass is needed just to recover its original evidence.
    candidate=copy.deepcopy(s)
    candidate["market_candidates"]["hstech"]={"status":"CANDIDATE_ONLY","selected":{"price":3469.14,"source":"fixture"}}
    pending=build(candidate,r,"fixture","a","b")
    gap=next(g for g in pending["gaps"] if g.get("key")=="hstech")
    assert gap["unverified_candidate"]["price"]==3469.14 and pending["market_mechanical_count"]==0
    assert len(h["discovery_coverage"])==6 and all(x["model_scan_required"] for x in h["discovery_coverage"].values())
    assert any(g.get("key")=="weibo" for g in h["gaps"])
    print("Model handoff gap, candidate preservation, coverage and mismatch checks passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--snapshot",type=Path)
    p.add_argument("--review",type=Path)
    p.add_argument("--output",type=Path,default=Path("global_digest_model_handoff.json"))
    a=p.parse_args()
    if a.self_test: self_test();return
    if not a.snapshot or not a.review: p.error("--snapshot and --review required")
    sb,rb=a.snapshot.read_bytes(),a.review.read_bytes()
    out=build(json.loads(sb),json.loads(rb),os.environ.get("GITHUB_RUN_ID","local-research"),digest(sb),digest(rb))
    a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({"market_mechanical_count":out["market_mechanical_count"],"required_markets":out["required_markets"],
                      "gap_count":len(out["gaps"]),"domestic_candidates":len(out["domestic_topic_candidates"]),
                      "current_window_candidates":len(out["current_window_feed_candidates"]),
                      "calendar_candidates":len(out["calendar_candidates"]),"publication_gate":out["publication_gate"]}))
if __name__=="__main__":
    main()
