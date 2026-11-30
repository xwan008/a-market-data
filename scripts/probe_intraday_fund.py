"""Read-only public fund endpoint diagnostics; no portfolio or publication."""
import concurrent.futures as cf
import datetime as dt
import json
import time
from urllib.parse import urlencode
import on_demand_market_probe as p
import intraday_focus_trial as f

def emit(**data):
    print(json.dumps(data,ensure_ascii=False,allow_nan=False),flush=True)

def probe_flow(sym,host):
    started=time.monotonic()
    params={"secid":("1." if sym.startswith("sh") else "0.")+sym[2:],"klt":"1","lmt":"300",
            "fields1":"f1,f2,f3,f7","fields2":"f51,f52,f53,f54,f55,f56,f57"}
    try:
        raw,received=p.get("https://"+host+".eastmoney.com/api/qt/stock/fflow/kline/get?"+urlencode(params),referer="https://quote.eastmoney.com/")
        block=json.loads(raw).get("data") or {}
        row=p.parse_eastmoney_flow(raw,received,sym)
        emit(symbol=sym,endpoint=host,quality=row["quality"],points=len(row["points"]),
             missing=len(row["missing_minutes"]),quote_at=row["last_minute_at"],received_at=row["received_at"],
             endpoint_main_net=row["points"][-1]["main_net"],elapsed_seconds=round(time.monotonic()-started,3))
    except Exception as exc:
        emit(symbol=sym,endpoint=host,status="FAILED",error=type(exc).__name__+":"+str(exc)[:140],elapsed_seconds=round(time.monotonic()-started,3))

def probe_single(sym):
    started=time.monotonic()
    try:
        d,received=f.east_request("stock/get",{"secid":("1." if sym.startswith("sh") else "0.")+sym[2:],
            "fields":"f57,f86,f48,f137,f138,f139,f140,f141,f142,f143,f144,f145,f146,f147,f148,f149,f150,f151,f152,f153,f154,f155",
            "fltt":"2","invt":"2"})
        emit(symbol=sym,endpoint="stock/get",identity=str(d.get("f57"))==sym[2:],
             received_at=received.isoformat(),fields=d,elapsed_seconds=round(time.monotonic()-started,3))
    except Exception as exc:
        emit(symbol=sym,endpoint="stock/get",status="FAILED",error=type(exc).__name__+":"+str(exc)[:140])

def probe_batch(symbols):
    try:
        rows=f.live_flow_anchors(symbols)
        emit(endpoint="ulist.np/get",requested=len(symbols),valid=len(rows),rows=rows)
    except Exception as exc:
        emit(endpoint="ulist.np/get",status="FAILED",error=type(exc).__name__+":"+str(exc)[:140])

def replay_published():
    # Replay the existing frozen 14:27 snapshot; do not alter its historical timestamps or synthesize anchors.
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    snap=json.loads((root/"research/intraday_focus_snapshot.json").read_text())
    for sym,row in snap["stocks"].items():
        c=row["components"]
        result=f.context_quality.flow_evidence(f.data(c,"minute"),f.data(c,"fund_flow"),
                   row.get("fund_flow_live_anchor",{}),row["metrics"]["volume_units_crosschecked"])
        assert result==row["fund_flow_evidence"], "FROZEN_REPLAY_CHANGED:"+sym
        emit(kind="frozen_replay",symbol=sym,slot=snap["slot"],**result)

def close_reconcile(sym,day):
    try:
        flow=p.eastmoney_flow(sym)
        q=p.quote("sina",sym)
        stamp=dt.datetime.fromisoformat(q["quote_at"])
        if q["quality"]!="CLOSE_TEST" or stamp.date().isoformat()!=day or stamp.time()<dt.time(15):
            raise ValueError("CLOSE_QUOTE_UNAVAILABLE")
        params={"secid":("1." if sym.startswith("sh") else "0.")+sym[2:],
                "fields1":"f1,f2,f3,f7","fields2":"f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63",
                "klt":101,"lmt":2,"end":day.replace("-",""),"ut":"b2884a393a59ad64002292a3e90d46a5"}
        url=f.history.frozen.EM+"?"+urlencode(params)
        raw,received=p.get(url,referer="https://data.eastmoney.com/")
        body=json.loads(raw); d=body.get("data") or {}
        if body.get("rc")!=0 or str(d.get("code"))!=sym[2:] or d.get("market")!=int(params["secid"][0]):
            raise ValueError("CLOSE_DAILY_IDENTITY")
        matches=[x.split(",") for x in d.get("klines",[]) if x.split(",")[0]==day]
        if len(matches)!=1 or len(matches[0])!=13:
            raise ValueError("CLOSE_DAILY_UNAVAILABLE")
        row=matches[0]
        daily=dict(zip(("date","main_net","small_net","mid_net","large_net","super_net","main_pct"),row[:7]))
        daily["close"]=row[11]
        close={"date":day,"close":q["price"],"amount":q["amount_raw"]}
        result=f.context_quality.reconcile_close_flow(flow,daily,close,day)
        emit(kind="close_reconcile",symbol=sym,**result)
    except Exception as exc:
        emit(kind="close_reconcile",symbol=sym,trade_date=day,status="UNVERIFIED",reason=type(exc).__name__+":"+str(exc)[:140])

def live_replay(sym):
    try:
        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            jobs={k:pool.submit(f.wrapped,fn) for k,fn in {
                "minute":lambda:p.minute(sym),"fund_flow":lambda:p.eastmoney_flow(sym),
                "sina_quote":lambda:p.quote("sina",sym),"tencent_quote":lambda:p.quote("tencent",sym)}.items()}
            cs={k:j.result() for k,j in jobs.items()}
        row={"components":cs,"metrics":f.metrics(cs)}
        anchor=f.resolve_flow_anchors({sym:row}).get(sym,{})
        evidence=f.context_quality.flow_evidence(f.data(cs,"minute"),f.data(cs,"fund_flow"),
                     anchor,row["metrics"]["volume_units_crosschecked"])
        emit(kind="live_replay",symbol=sym,components={k:v["status"] for k,v in cs.items()},
             anchor_source=anchor.get("source"),volume_units=row["metrics"]["volume_units_crosschecked"],**evidence)
    except Exception as exc:
        emit(kind="live_replay",symbol=sym,status="UNVERIFIED",reason=type(exc).__name__+":"+str(exc)[:140])

def main():
    symbols=["sh600105","sh601899","sz000698","sz002815"]
    emit(probe_started=p.now().isoformat())
    replay_published()
    if p.now().time()>=dt.time(15,0):
        day=p.now().date().isoformat()
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            for x in pool.map(lambda sym:close_reconcile(sym,day),symbols): pass
    elif dt.time(13)<=p.now().time()<dt.time(15):
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            for x in pool.map(live_replay,symbols): pass
    with cf.ThreadPoolExecutor(max_workers=5) as pool:
        tasks=[pool.submit(probe_flow,sym,host) for sym in symbols for host in ("push2","push2his")]
        tasks += [pool.submit(probe_batch,symbols)]
        tasks += [pool.submit(probe_single,sym) for sym in symbols]
        for task in tasks: task.result()
    emit(probe_finished=p.now().isoformat())

if __name__=="__main__":
    main()
