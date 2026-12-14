"""Package the current collection for the daily digest; missing rows are local."""
from __future__ import annotations
import argparse
import json
from collections import Counter
from pathlib import Path
from global_digest_source_probe import YAHOO, ASIA_INDEX
from global_digest_snapshot_research import stamp
from global_digest_research_material import compact_candidate, metadata_candidate

def prepare_batches(feeds, domestic):
    """Index every candidate exactly once; preserve original evidence and order."""
    batches=[]
    for kind, rows, keys in (
        ("feed", feeds, ("discovery_scope", "source_id")),
        ("hot", domestic, ("platform",)),
    ):
        groups={}
        for i, row in enumerate(rows):
            group=tuple(row.get(k) or "unknown" for k in keys)
            groups.setdefault(group, []).append(i)
        for group, indices in groups.items():
            for start in range(0, len(indices), 25):
                part=indices[start:start+25]
                batches.append({"id":len(batches)+1,"kind":kind,
                                "group":list(group),"indices":part,"count":len(part)})
    return batches

def build(snapshot):
    markets={}; gaps=[]
    attempts={x["name"]:x for x in snapshot.get("source_attempts",[])}
    for key in YAHOO:
        entry=snapshot["market_candidates"].get(key,{})
        q=entry.get("selected")
        # Normalization already checks symbol, unit, price, and selects the
        # latest completed calendar session for daily bars.
        if not q:
            names=("cn_tencent_batch","cn_sina_batch") if key in ("sse","szse","chinext","star50") else ("sina_spot_quote_batch",) if key in ("gold","silver") else ("public_copper",) if key=="copper" else ("yahoo_"+key,"eastmoney_"+key) if key in ASIA_INDEX else ("yahoo_"+key,)
            gaps.append({"module":"markets","key":key,"reason":"NO_USABLE_QUOTE",
                         "errors":entry.get("errors",[]),
                         "attempts":[{k:attempts[n].get(k) for k in ("name","status","source","errors")} for n in names if n in attempts]})
            continue
        # Spot reference quotes have an actual timestamp, not a guessed trade date.
        # A dated copper reference may lag; preserve the source date explicitly.
        change=q.get("change_pct")
        if key not in ("gold","silver","copper"):
            try:
                session=snapshot.get("market_sessions",{}).get(key)
                if not session:
                    raise ValueError("SESSION_UNAVAILABLE")
                if q["trade_date"]!=session["expected_trade_date"]:
                    raise ValueError("SESSION_DATE_MISMATCH")
                if q.get("quote_at") and stamp(q["quote_at"])<stamp(session["session_close_at"]):
                    raise ValueError("INTRADAY_QUOTE")
                prior=q.get("prior_bar")
                if change is None and prior and prior.get("provider_local_date")==session["prior_trade_date"]:
                    change=(q["price"]/prior["close"]-1)*100
            except (ValueError,KeyError,TypeError,ImportError) as exc:
                gaps.append({"module":"markets","key":key,"reason":str(exc)})
                continue
        markets[key]={k:q.get(k) for k in ("market_id","price","unit","trade_date","quote_at","provider_symbol","provider_name","contract_month","quote_type","observed_at")}
        markets[key].update(source_url=q["source"],change_pct=change)
        if key not in ("gold","silver","copper"):
            markets[key]["quote_type"]="dated_post_close_index_quote" if q.get("quote_at") else "supplier_named_contract_daily_close_not_official_settlement" if key=="wti" else "supplier_daily_bar_close"
        if key in ("gold","silver"):
            markets[key]["prior_reference_type"]=q.get("prior_reference_type")
        if key=="copper":
            markets[key]["note"]="Latest available supplier daily reference; date shown, not necessarily latest market session."
    hot=snapshot.get("domestic_hotlist_candidates") or {}
    domestic=[]
    if hot.get("observed_by_cutoff"):
        for platform,items in hot.get("items",{}).items():
            domestic.extend({"platform":platform,**x,"source":hot["source"],"observed_at":hot["observed_at"]} for x in items)
    for extra in snapshot.get("supplemental_domestic_candidates",[]):
        if not extra.get("observed_by_cutoff"): continue
        if extra["name"]=="weibo_direct":
            domestic.extend({"platform":"weibo",**x,"source":extra["source"],"observed_at":extra["observed_at"]} for x in extra["data"].get("items",{}).get("weibo",[]))
        elif extra["name"]=="baidu_hot_fallback":
            domestic.extend({"platform":"baidu",**x,"source":extra["source"],"observed_at":extra["observed_at"]} for x in extra["data"].get("items",[]))
    feeds=snapshot.get("rss_candidates",[])
    eligible=[x for x in feeds if x.get("within_window_candidate")]
    clues=[x for x in feeds if not x.get("within_window_candidate") and not x.get("published_at")]
    schedule=[x for x in snapshot.get("upcoming_schedule_candidates",[])+snapshot.get("date_only_schedule_candidates",[]) if x.get("observed_by_cutoff")]
    published=[compact_candidate(x) for x in eligible]
    out={"schema_version":3,"result_kind":"global_digest","cutoff_at":snapshot["cutoff_at"],
            "started_at":snapshot["probe_started_at"],"markets":markets,"gaps":gaps,
            "required_markets":len(YAHOO),"domestic_topic_candidates":domestic,
            "current_window_feed_candidates":published,
            "unverified_feed_clues":[metadata_candidate(x) for x in clues],
            "calendar_candidates":schedule,"calendar_source_status":{x["name"]:x["status"] for x in snapshot.get("calendar_sources",[])},
            "discovery_sources":snapshot.get("discovery_source_status",[])}
    counts=Counter(x["research_material"]["kind"] for x in published)
    out["material_coverage"]={"candidate_count":len(published),
                              "with_text":sum(bool(x["research_material"]["text"]) for x in published),
                              "by_kind":dict(counts)}
    out["research_batches"]=prepare_batches(published, domestic)
    return out

def self_test():
    cut="2026-12-09T07:41:00+08:00"
    s={"cutoff_at":cut,"probe_started_at":cut,"market_candidates":{}}
    assert len(build(s)["gaps"])==14
    s["market_candidates"]["gold"]={"selected":{"market_id":"gold","price":3753.46,"unit":"USD/troy oz","source":"fixture","quote_at":cut,"change_pct":-0.1}}
    out=build(s)
    assert out["markets"]["gold"]["price"]==3753.46 and len(out["gaps"])==13
    assert out["markets"]["gold"]["trade_date"] is None
    assert out["research_batches"] == []
    feeds=[{"source_id":"a","discovery_scope":"tech_cn"} for _ in range(51)]
    feeds.append({"source_id":"b","discovery_scope":"macro_cn"})
    hot=[{"platform":"weibo"},{"platform":"zhihu"}]
    batches=prepare_batches(feeds,hot)
    assert [b["count"] for b in batches]==[25,25,1,1,1,1]
    for kind, rows in (("feed",feeds),("hot",hot)):
        assert sorted(i for b in batches if b["kind"]==kind for i in b["indices"])==list(range(len(rows)))
    print("Partial market collection and timestamped spot quote passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--snapshot",type=Path)
    p.add_argument("--output",type=Path,default=Path("global_digest_model_handoff.json"))
    a=p.parse_args()
    if a.self_test: self_test(); return
    snapshot=json.loads(a.snapshot.read_text(encoding="utf-8"))
    out=build(snapshot)
    a.output.write_text(json.dumps(out,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    print("DIGEST_DATA",len(out["markets"]),"/",out["required_markets"],"markets",len(out["current_window_feed_candidates"]),"news")

if __name__=="__main__":
    main()
