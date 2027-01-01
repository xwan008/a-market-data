"""Package the current collection for the daily digest; missing rows are local."""
from __future__ import annotations
import argparse
import json
import re
from collections import Counter
from pathlib import Path
from global_digest_source_probe import YAHOO, ASIA_INDEX, ASIA_PROVIDERS, bls_url
from global_digest_calendars import NY, SOURCES, ism_gaps, local_dates
from global_digest_snapshot_research import BJ, stamp
from global_digest_session_review import copper_expected_date
from global_digest_research_material import compact_candidate, metadata_candidate
from global_digest_research_budget import attach_view
from global_digest_selection import select_news


def select_candidates(feeds):
    return select_news([r for r in feeds if r.get("within_window_candidate")])


def news_windows(sources, feeds, selected):
    """Observed article spans before and after selection, not a completeness guarantee."""
    def span(rows, name):
        times = [stamp(r["published_at"]).astimezone(BJ) for r in rows if r.get("source_id") == name
                 and r.get("within_window_candidate") and r.get("published_at")]
        return {"count": len(times), "first": min(times).isoformat() if times else None,
                "last": max(times).isoformat() if times else None}

    return [dict(s, window={"eligible": span(feeds, s["name"]), "retained": span(selected, s["name"])})
            for s in sources]


def build(snapshot):
    markets={}; gaps=[]
    attempts={x["name"]:x for x in snapshot.get("source_attempts",[])}
    for key in YAHOO:
        entry=snapshot["market_candidates"].get(key,{})
        q=entry.get("selected")
        # Normalization already checks symbol, unit, price, and selects the
        # latest completed calendar session for daily bars.
        if not q:
            names = (("cn_tencent_batch", "cn_sina_batch") if key in ("sse","szse","chinext","star50")
                     else ("sina_spot_quote_batch",) if key in ("gold","silver")
                     else ("public_copper","annual_copper","metalsmarket_copper") if key=="copper"
                     else tuple(p+"_"+key for p in ASIA_PROVIDERS) if key in ASIA_INDEX
                     else ("yahoo_"+key,))
            gaps.append({"module":"markets","key":key,"reason":"NO_USABLE_QUOTE",
                         "errors":entry.get("errors",[]),
                         "expected_date":snapshot.get("market_sessions",{}).get(key,{}).get("expected_trade_date"),
                         "attempts":[{k:attempts[n].get(k) for k in ("name","status","source","errors","dates")} for n in names if n in attempts]})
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
            expected = copper_expected_date(stamp(snapshot["cutoff_at"]))
            markets[key]["expected_date"] = expected
            if not expected or q["trade_date"] < expected:
                gaps.append({"module": "markets", "key": key,
                             "reason": "COPPER_REFERENCE_OVERDUE" if expected else "LME_CALENDAR_UNAVAILABLE",
                             "expected_date": expected, "trade_date": q["trade_date"]})
    feeds=snapshot.get("rss_candidates",[])
    eligible,selection=select_candidates(feeds)
    clues=[x for x in feeds if not x.get("within_window_candidate") and not x.get("published_at")]
    schedule=[x for x in snapshot.get("upcoming_schedule_candidates",[])+snapshot.get("date_only_schedule_candidates",[]) if x.get("observed_by_cutoff")]
    published=[compact_candidate(x) for x in eligible]
    out={"schema_version":3,"result_kind":"global_digest","cutoff_at":snapshot["cutoff_at"],
            "started_at":snapshot["probe_started_at"],"markets":markets,"gaps":gaps,
            "required_markets":len(YAHOO),
            "current_window_feed_candidates":published,
            "unverified_feed_clues":[metadata_candidate(x) for x in clues],
            "calendar_candidates":schedule,"calendar_source_status":{x["name"]:x["status"] for x in snapshot.get("calendar_sources",[])},
            "discovery_sources":news_windows(snapshot.get("discovery_source_status", []), feeds, published),
            "source_selection":selection}
    counts=Counter(x["research_material"]["kind"] for x in published)
    # Construct official recheck URLs locally. Never follow URLs from a response.
    out["calendar_rechecks"] = {}
    out["calendar_recovery"] = {s["name"]: s["recovery"] for s in snapshot.get("calendar_sources", [])
                                if s.get("recovery")}
    for source in snapshot.get("calendar_sources", []):
        if source["status"] == "PROBE_OK":
            continue
        name = source["name"]
        month = re.fullmatch(r"bls_(20\d{2})_(0[1-9]|1[0-2])", name)
        if month:
            out["calendar_rechecks"][name] = bls_url(int(month[1]), int(month[2]))
        elif name == "intl_ism":
            out["calendar_rechecks"][name] = SOURCES["ism"][2]
            first, last = local_dates(stamp(out["started_at"]), NY)
            events = (source.get("data") or {}).get("events", []) if source["status"] == "COVERAGE_LIMITED" else []
            out["ism_monthly_rechecks"] = [
                [day.strftime("%Y-%m"), title, url] for day, title, url in ism_gaps(first, last, events)
            ]
    out["calendar_errors"] = {
        r["name"]: r.get("errors") or [(r.get("data") or {}).get("parse_error") or r["status"]]
        for r in snapshot.get("calendar_sources", [])
        if r["status"] != "PROBE_OK"
    }
    out["material_coverage"]={"candidate_count":len(published),
                              "with_text":sum(bool(x["research_material"]["text"]) for x in published),
                              "by_kind":dict(counts)}
    return attach_view(out)

def self_test():
    cut="2026-12-09T07:41:00+08:00"
    s={"cutoff_at":cut,"probe_started_at":cut,"market_candidates":{}}
    assert len(build(s)["gaps"])==14
    s["market_candidates"]["gold"]={"selected":{"market_id":"gold","price":3753.46,"unit":"USD/troy oz","source":"fixture","quote_at":cut,"change_pct":-0.1}}
    out=build(s)
    assert out["markets"]["gold"]["price"]==3753.46 and len(out["gaps"])==13
    assert out["markets"]["gold"]["trade_date"] is None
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
    print("CALENDAR_ERRORS", json.dumps(out["calendar_errors"]))
    print("CALENDAR_RECHECKS", json.dumps(sorted(out["calendar_rechecks"])))
    print("RSS_REJECTED", json.dumps({r["name"]:r["rejected_titles"]
                                      for r in out["discovery_sources"] if r.get("rejected_titles")}))
    a.output.write_text(json.dumps(out,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    print("DIGEST_DATA",len(out["markets"]),"/",out["required_markets"],"markets",len(out["current_window_feed_candidates"]),"news")

if __name__=="__main__":
    main()
