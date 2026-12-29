"""Independent auxiliary evidence checks. No trading decisions or synthetic data."""
import datetime as dt
import math
import intraday_market_sources as p

FLOW_KEYS=("main_net","small_net","mid_net","large_net","super_net")
CUMULATIVE_ONLY="CUMULATIVE_ONLY_CANDIDATE"
ISOLATED_WINDOWS="ISOLATED_WINDOW_CANDIDATE"

def isolate_windows(out, source):
    """Keep locally verified windows separate from normal, full-grade evidence."""
    windows=out["windows"]
    out.update(status="UNVERIFIED",windows={},reason="EXCESS_ABNORMAL_INTERVALS")
    if windows:
        out.update(status=ISOLATED_WINDOWS,source=source,auxiliary_windows=windows)
    return out

def opening_slot(slot):
    return (slot is not None and slot.tzinfo is not None and
            slot.astimezone(p.TZ).time()==dt.time(9,37))

def opening_cumulative(slot, minute, flow, anchor, bound, out, *, provider):
    """Only after the provider's original anchor checks. Reject the per-minute
    interpretation even allowing the entire opening auction as unobserved flow.
    """
    if not opening_slot(slot) or not out["anchor_matches"] or flow.get("source")!=provider:
        return out
    tencent=provider=="tencent"
    sources=("tencent",) if tencent else ("eastmoney_ulist","eastmoney_stock_get")
    if anchor.get("source") not in sources or flow.get("excluded_invalid_times") or minute.get("excluded_invalid_times"):
        return out
    opening=slot.astimezone(p.TZ).replace(minute=30)
    points=flow["points"]
    prices=minute["points"]
    # Require the actual auction and every completed point to a common endpoint.
    if len(prices)!=len(points)+1 or not math.isfinite(bound):
        return out
    times=[opening+dt.timedelta(minutes=i) for i in range(len(prices))]
    if (not slot<=times[-1]<=slot+dt.timedelta(minutes=5) or
            [x["time"] for x in prices]!=[t.strftime("%H%M") for t in times] or
            [x["time"] for x in points]!=[t.isoformat() for t in times[1:]] or
            flow.get("last_minute_at")!=times[-1].isoformat() or
            minute.get("trade_date")!=opening.date().isoformat()):
        return out
    amounts=[x["cumulative_amount_raw"] for x in prices]
    if amounts[0]<0 or not all(map(math.isfinite,amounts)) or any(b<=a for a,b in zip(amounts,amounts[1:])):
        return out
    if out["delta_bound_failures"] or out["comparable_intervals"]!=len(points)-1:
        return out
    for i,x in enumerate(points,1):
        if any(not math.isfinite(x[k]) or abs(x[k])>amounts[i]*1.05 for k in FLOW_KEYS):
            return out
        tolerance=2 if tencent else max(100,abs(x["main_net"])*.001)
        if abs(x["main_net"]-x["large_net"]-x["super_net"])>tolerance:
            return out
        if tencent and abs(x["main_net"]+x["mid_net"]+x["small_net"])>2:
            return out
    if any(not math.isfinite(anchor[k]) for k in FLOW_KEYS):
        return out
    difference=abs(math.fsum(x["main_net"] for x in points)-anchor["main_net"])
    limit=amounts[0]+bound
    if not math.isfinite(difference) or difference<=limit:
        return out
    # Tencent's provisional tail is for reconciliation only, never for display.
    point=points[-2] if tencent else points[-1]
    return {**out,"status":CUMULATIVE_ONLY,"reason":None,"windows":{},"asof":point["time"],
            "source":provider,"main_net_cny_candidate":point["main_net"],
            "anchor_endpoint_asof":points[-1]["time"],"provider_timestamp_verified":not tencent,
            "per_minute_difference_cny":difference,"per_minute_limit_cny":limit}

def flow_evidence(minute, flow, anchor, units, *, slot=None):
    """Compare cumulative hypothesis against aligned turnover and same-source live totals.
    No unconditional promotion: the result remains a live candidate.
    """
    out={"status":"UNVERIFIED","comparable_intervals":0,"raw_bound_failures":0,
         "delta_bound_failures":0,"anchor_checked":False,"anchor_matches":False,
         "windows":{},"asof":None}
    if not flow:
        return {**out,"reason":"FLOW_UNAVAILABLE"}
    if not units:
        return {**out,"reason":"TURNOVER_ALIGNMENT_UNVERIFIED"}
    if (minute.get("quality")!="LIVE" or flow.get("quality")!="LIVE"
            or minute.get("missing_minutes") or flow.get("missing_minutes")):
        return {**out,"reason":"MINUTE_OR_FLOW_COVERAGE_UNVERIFIED"}
    mp={x["time"]:x for x in minute.get("points",[])}
    fp={x["time"][11:16].replace(":",""):x for x in flow.get("points",[])}
    labels=sorted(set(mp)&set(fp))
    if len(labels)<2:
        return {**out,"reason":"COMPARABLE_INTERVALS_INSUFFICIENT"}
    def clock(label):
        return dt.datetime.strptime(label,"%H%M")
    def interval(a,b):
        return (clock(b)-clock(a)).total_seconds()/60
    def amount(a,b):
        return mp[b]["cumulative_amount_raw"]-mp[a]["cumulative_amount_raw"]
    bad=[]
    clean_proofs=0
    for a,b in zip(labels,labels[1:]):
        if interval(a,b)!=1:
            continue
        value=amount(a,b)
        if value<=0:
            continue
        out["comparable_intervals"]+=1
        bound=value*1.05
        raw_exceeds=abs(fp[b]["main_net"])>bound
        out["raw_bound_failures"]+=raw_exceeds
        if any(abs(fp[b][k]-fp[a][k])>bound for k in FLOW_KEYS):
            bad.append([a,b])
        elif raw_exceeds:
            clean_proofs+=1
    out["delta_bound_failures"]=len(bad)
    end=labels[-1]
    out["asof"]=fp[end]["time"]
    n=out["comparable_intervals"]
    isolated=len(bad)>max(1,n*.02)
    proofs=clean_proofs if isolated else out["raw_bound_failures"]
    insufficient=proofs<max(3,n*.1)
    if isolated:
        out["excluded_intervals"]=bad
    if n==0:
        return {**out,"reason":"COMPARABLE_INTERVALS_INSUFFICIENT"}
    if insufficient:
        if not opening_slot(slot) or out["delta_bound_failures"]:
            return {**out,"reason":"CUMULATIVE_SEMANTICS_UNVERIFIED"}
    elif not isolated:
        out["status"]="CUMULATIVE_SUPPORTED"
    if not anchor:
        return {**out,"reason":"ANCHOR_UNAVAILABLE"}
    if isolated and (flow.get("source")!="eastmoney"
                     or anchor.get("source") not in ("eastmoney_ulist","eastmoney_stock_get")):
        return {**out,"reason":"ANCHOR_SOURCE_MISMATCH"}
    try:
        stamp=dt.datetime.fromisoformat(anchor["quote_at"])
        fstamp=dt.datetime.fromisoformat(fp[end]["time"])
        age=(stamp-fstamp).total_seconds()
        av=anchor["amount_cny"]
        mv=mp[end]["cumulative_amount_raw"]
        change=av-mv
        # The anchor can be slightly later; use the additional turnover as a physical bound.
        if not (anchor.get("quality")=="LIVE" and 0<=age<=60 and av>0 and change>=0):
            return {**out,"reason":"ANCHOR_PRECONDITIONS_UNMET"}
        bound=change+max(100,0.002*av)
        out["anchor_matches"]=all(abs(anchor[k]-fp[end][k])<=bound for k in FLOW_KEYS)
        out["anchor_checked"]=True
    except (ValueError,TypeError,KeyError):
        return {**out,"reason":"ANCHOR_PRECONDITIONS_UNMET"}
    if not out["anchor_matches"]:
        return {**out,"reason":"ANCHOR_NET_DIFFERENCE_EXCEEDS_TURNOVER"}
    if insufficient:
        out["reason"]="CUMULATIVE_SEMANTICS_UNVERIFIED"
        return opening_cumulative(slot,minute,flow,anchor,bound,out,provider="eastmoney")
    if not isolated:
        out["status"]="LIVE_CROSSCHECKED_CANDIDATE"
    # A live candidate does not establish completed-session reconciliation.
    for n in (5,15):
        start=(clock(end)-dt.timedelta(minutes=n)).strftime("%H%M")
        seq=[(clock(start)+dt.timedelta(minutes=i)).strftime("%H%M") for i in range(n+1)]
        if not all(t in mp and t in fp for t in seq):
            continue
        if start<"1300"<=end:
            continue
        total=amount(start,end)
        if total<=0:
            continue
        delta={k:fp[end][k]-fp[start][k] for k in FLOW_KEYS}
        if any(abs(v)>total*1.05 for v in delta.values()):
            continue
        if any(amount(a,b)<=0 or any(abs(fp[b][k]-fp[a][k])>amount(a,b)*1.05 for k in FLOW_KEYS)
               for a,b in zip(seq,seq[1:])):
            continue
        out["windows"][str(n)]={"net_cny_candidate":delta,"turnover_cny":total,
                                "main_net_pct_candidate":100*delta["main_net"]/total,
                                "start":fp[start]["time"],"end":fp[end]["time"]}
    if isolated:
        return isolate_windows(out,"eastmoney")
    if not out["windows"]:
        out["reason"]="NO_VALID_WINDOW"
    return out
