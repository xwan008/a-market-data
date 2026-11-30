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

def main():
    symbols=["sh600105","sh601899","sz000698","sz002815"]
    emit(probe_started=p.now().isoformat())
    with cf.ThreadPoolExecutor(max_workers=5) as pool:
        tasks=[pool.submit(probe_flow,sym,host) for sym in symbols for host in ("push2","push2his")]
        tasks += [pool.submit(probe_batch,symbols)]
        tasks += [pool.submit(probe_single,sym) for sym in symbols]
        for task in tasks: task.result()
    emit(probe_finished=p.now().isoformat())

if __name__=="__main__":
    main()
