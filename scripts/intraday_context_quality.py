"""Independent auxiliary evidence checks. No trading decisions or synthetic data."""
import datetime as dt
import math
import re
from html.parser import HTMLParser
import intraday_market_sources as p

FLOW_KEYS=("main_net","small_net","mid_net","large_net","super_net")
CUMULATIVE_ONLY="CUMULATIVE_ONLY_CANDIDATE"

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
    if not units or minute.get("quality")!="LIVE" or flow.get("quality")!="LIVE":
        return out
    if minute.get("missing_minutes") or flow.get("missing_minutes"):
        return out
    mp={x["time"]:x for x in minute.get("points",[])}
    fp={x["time"][11:16].replace(":",""):x for x in flow.get("points",[])}
    labels=sorted(set(mp)&set(fp))
    if len(labels)<2:
        return out
    def clock(label):
        return dt.datetime.strptime(label,"%H%M")
    def interval(a,b):
        return (clock(b)-clock(a)).total_seconds()/60
    def amount(a,b):
        return mp[b]["cumulative_amount_raw"]-mp[a]["cumulative_amount_raw"]
    for a,b in zip(labels,labels[1:]):
        if interval(a,b)!=1:
            continue
        value=amount(a,b)
        if value<=0:
            continue
        out["comparable_intervals"]+=1
        bound=value*1.05
        out["raw_bound_failures"]+=abs(fp[b]["main_net"])>bound
        out["delta_bound_failures"]+=any(abs(fp[b][k]-fp[a][k])>bound for k in FLOW_KEYS)
    end=labels[-1]
    out["asof"]=fp[end]["time"]
    n=out["comparable_intervals"]
    insufficient=out["raw_bound_failures"]<max(3,n*.1)
    if n==0 or out["delta_bound_failures"]>max(1,n*.02):
        return out
    if insufficient:
        if not opening_slot(slot) or out["delta_bound_failures"]:
            return out
    else:
        out["status"]="CUMULATIVE_SUPPORTED"
    try:
        stamp=dt.datetime.fromisoformat(anchor["quote_at"])
        fstamp=dt.datetime.fromisoformat(fp[end]["time"])
        age=(stamp-fstamp).total_seconds()
        av=anchor["amount_cny"]
        mv=mp[end]["cumulative_amount_raw"]
        change=av-mv
        # The anchor can be slightly later; use the additional turnover as a physical bound.
        if anchor.get("quality")=="LIVE" and 0<=age<=60 and av>0 and change>=0:
            out["anchor_checked"]=True
            bound=change+max(100,0.002*av)
            out["anchor_matches"]=all(abs(anchor[k]-fp[end][k])<=bound for k in FLOW_KEYS)
    except (ValueError,TypeError,KeyError):
        pass
    if not out["anchor_matches"]:
        return out
    if insufficient:
        return opening_cumulative(slot,minute,flow,anchor,bound,out,provider="eastmoney")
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
    return out

class _ActivityHTML(HTMLParser):
    """Extract the first table and the dedicated timestamp element without optional libraries."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows=[]; self.meta=[]; self.table_depth=0
        self.table_done=False; self.row=None; self.cell=None; self.meta_depth=0

    def handle_starttag(self, tag, attrs):
        if tag=="div":
            if self.meta_depth:
                self.meta_depth+=1
            elif "market-activity-meta" in dict(attrs).get("class","").split():
                self.meta_depth=1
        if tag=="table" and not self.table_done:
            self.table_depth+=1
        if self.table_depth==1:
            if tag=="tr":
                self.row=[]
            elif tag in ("td","th") and self.row is not None:
                self.cell=[]

    def handle_data(self, data):
        if self.meta_depth:
            self.meta.append(data)
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag=="div" and self.meta_depth:
            self.meta_depth-=1
        if self.table_depth==1:
            if tag in ("td","th") and self.cell is not None and self.row is not None:
                self.row.append("".join(self.cell).strip()); self.cell=None
            elif tag=="tr" and self.row is not None:
                self.rows.append(self.row); self.row=None
        if tag=="table" and self.table_depth:
            self.table_depth-=1
            if not self.table_depth:
                self.table_done=True

def parse_activity(html, received):
    """Legu describes its scope as Shanghai/Shenzhen; never relabel it as all A."""
    parser=_ActivityHTML(); parser.feed(html); parser.close()
    values={}
    names={"上涨":"up","下跌":"down","平盘":"flat","停牌":"suspended",
           "涨停":"limit_up","跌停":"limit_down"}
    for row in parser.rows:
        for i in range(0,min(len(row)-1,6),2):
            key=names.get(row[i])
            if key:
                num=float(row[i+1].replace(",",""))
                if not math.isfinite(num) or num<0 or not num.is_integer():
                    raise ValueError("ACTIVITY_COUNT_INVALID")
                if key in values and values[key]!=int(num):
                    raise ValueError("ACTIVITY_DUPLICATE")
                values[key]=int(num)
    if set(values)!=set(names.values()) or sum(values[k] for k in ("up","down","flat","suspended"))<3000:
        raise ValueError("ACTIVITY_COVERAGE_INVALID")
    if values["limit_up"]>values["up"] or values["limit_down"]>values["down"]:
        raise ValueError("ACTIVITY_COUNT_CONFLICT")
    match=re.search(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}"," ".join(parser.meta))
    if not match:
        raise ValueError("ACTIVITY_TIME_UNVERIFIED")
    stamp=dt.datetime.fromisoformat(match.group()).replace(tzinfo=p.TZ)
    return {"source":"legulegu","scope":"provider_shanghai_shenzhen_scope_not_all_A_verified",
            "quote_at":stamp.isoformat(),"received_at":received.isoformat(),
            "quality":p.classify(stamp,received),"counts":values,
            "coverage_verified":False}

def market_activity():
    html,received=p.get("https://legulegu.com/stockdata/market-activity",referer="https://legulegu.com/")
    return parse_activity(html,received)
