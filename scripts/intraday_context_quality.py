"""Independent auxiliary evidence checks. No trading decisions or synthetic data."""
import datetime as dt
import math
import re
from html.parser import HTMLParser
import on_demand_market_probe as p

FLOW_KEYS=("main_net","small_net","mid_net","large_net","super_net")

def flow_evidence(minute, flow, anchor, units):
    """Compare cumulative hypothesis against aligned turnover and same-source live totals.
    No unconditional promotion: close reconciliation remains a separate acceptance test.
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
    if len(labels)<21:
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
    if n<20 or out["raw_bound_failures"]<max(3,n*.1) or out["delta_bound_failures"]>max(1,n*.02):
        return out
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
    out["status"]="LIVE_CROSSCHECKED_CANDIDATE"
    # Still candidate until an independent completed-session replay reconciles endpoint semantics.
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

def reconcile_close_flow(flow, daily, close_quote, day):
    """Exact completed-session comparison, not a promotion of prior intraday snapshots."""
    out={"status":"UNVERIFIED","trade_date":day,"reason":None}
    try:
        expected=dt.date.fromisoformat(day)
        if flow.get("source")!="eastmoney" or flow.get("quality")!="CLOSE_TEST" or flow.get("missing_minutes") or flow.get("excluded_invalid_times") or flow.get("excluded_future_times"):
            raise ValueError("CLOSE_FLOW_INCOMPLETE")
        if dt.datetime.fromisoformat(flow["received_at"]).date()!=expected or dt.datetime.fromisoformat(flow["received_at"]).time()<dt.time(15,0):
            raise ValueError("CLOSE_FLOW_NOT_COMPLETED")
        points=flow["points"]
        stamps=[dt.datetime.fromisoformat(x["time"]) for x in points]
        required={f"{h:02d}{m:02d}" for h,m in [(9,i) for i in range(31,60)]+[(10,i) for i in range(60)]+[(11,i) for i in range(31)]+[(13,i) for i in range(1,60)]+[(14,i) for i in range(60)]+[(15,0)]}
        if not stamps or any(t.date()!=expected for t in stamps) or stamps!=sorted(set(stamps)) or not required.issubset({t.strftime("%H%M") for t in stamps}) or stamps[-1].time()!=dt.time(15):
            raise ValueError("CLOSE_FLOW_SESSION_MISMATCH")
        if daily.get("date")!=day or close_quote.get("date")!=day:
            raise ValueError("CLOSE_DAILY_DATE_MISMATCH")
        amount=p.number(close_quote["amount"])
        if amount<=0 or abs(p.number(daily["close"])-p.number(close_quote["close"]))>=.005:
            raise ValueError("CLOSE_QUOTE_MISMATCH")
        totals={k:p.number(daily[k]) for k in FLOW_KEYS}
        if abs(totals["main_net"]-totals["large_net"]-totals["super_net"])>1 or abs(totals["main_net"]+totals["small_net"]+totals["mid_net"])>max(64,amount*1e-7):
            raise ValueError("CLOSE_DAILY_CLASSIFICATION")
        if abs(p.number(daily["main_pct"])-100*totals["main_net"]/amount)>.0051:
            raise ValueError("CLOSE_DAILY_RATIO")
        if any(abs(v)>amount for v in totals.values()):
            raise ValueError("CLOSE_DAILY_AMOUNT")
        delta={k:p.number(points[-1][k])-totals[k] for k in FLOW_KEYS}
        # Tight rounding tolerance only, not a percent of full daily turnover.
        tolerances={k:max(100,abs(totals[k])*0.0001) for k in FLOW_KEYS}
        out.update(differences_cny=delta,tolerances_cny=tolerances,close_amount_cny=amount,
                   endpoint_main_net_cny=points[-1]["main_net"],daily_main_net_cny=totals["main_net"])
        if any(abs(delta[k])>tolerances[k] for k in FLOW_KEYS):
            raise ValueError("CLOSE_FUND_TOTAL_MISMATCH")
        out["status"]="CLOSE_RECONCILED"
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        out["reason"]=str(exc)[:100]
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
