"""Strict, date-scoped suspension evidence for trailing completed-day K-line gaps."""
from __future__ import annotations
import datetime as dt
import json
import math
import subprocess
import sys
from pathlib import Path

OFFICIAL_SOURCE="official_announcement"
PROVIDER_SOURCE="eastmoney_akshare_stock_tfp_em"

def official_events(path):
    try:
        payload=json.loads(Path(path).read_text(encoding="utf-8"))
        if payload.get("schema_version")!=1 or not isinstance(payload.get("events"),list):
            return []
        return [r for r in payload["events"] if isinstance(r,dict)
                and r.get("source")==OFFICIAL_SOURCE
                and str(r.get("source_url","")).startswith(("https://static.cninfo.com.cn/","https://disc.static.szse.cn/","https://www.sse.com.cn/"))]
    except (OSError,ValueError,TypeError,AttributeError):
        return []

# Isolate the optional vendor request so a hung upstream cannot block the scan.
_PROVIDER_SCRIPT=r"""
import akshare as ak
import json,sys
frame=ak.stock_tfp_em(date=sys.argv[1].replace("-",""))
targets=set(sys.argv[2:])
out=[]
for row in frame.to_dict("records"):
    code=str(row.get("代码","")).zfill(6)
    if code not in targets:
        continue
    kind=str(row.get("停牌期限",""))
    if kind not in ("停牌一天","停牌一日","连续停牌"):
        continue
    out.append({"code":code,"start_date":str(row.get("停牌时间",""))[:10],
                "end_date":str(row.get("停牌截止时间",""))[:10],
                "resume_date":str(row.get("预计复牌时间",""))[:10],
                "scope":"FULL_SESSION","source":"eastmoney_akshare_stock_tfp_em",
                "source_url":"https://data.eastmoney.com/tfpxx/",
                "duration_label":kind,"reason":str(row.get("停牌原因",""))[:120]})
print(json.dumps(out,ensure_ascii=False))
"""

def provider_events(symbols,expected):
    if not symbols:
        return []
    try:
        result=subprocess.run([sys.executable,"-c",_PROVIDER_SCRIPT,expected,
                               *sorted({sym[2:] for sym in symbols})],
                              capture_output=True,text=True,timeout=8,check=True)
        rows=json.loads(result.stdout)
        if not isinstance(rows,list):
            return []
        return [dict(row,queried_at=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat())
                for row in rows if isinstance(row,dict) and row.get("source")==PROVIDER_SOURCE]
    except (OSError,ValueError,TypeError,subprocess.SubprocessError):
        return []

def validate_gap(sym,bars,expected,sessions,live,events):
    latest=bars[-1].get("date") if bars else None
    result={"status":"INVALID_DAILY_GAP","latest_completed_stock_date":latest,
            "expected_market_date":expected,"missing_market_sessions":[]}
    try:
        dates=[dt.date.fromisoformat(b["date"]) for b in bars]
        last=dates[-1]
        baseline=dt.date.fromisoformat(expected)
        if not sym or len(bars)<30 or dates!=sorted(set(dates)) or last>=baseline:
            return result
        if not all(d in sessions for d in dates) or baseline not in sessions:
            return result
        if any(not math.isfinite(float(b["volume_raw"])) or float(b["volume_raw"])<=0 for b in bars):
            return result
        close=float(bars[-1]["close"])
        if not math.isfinite(close) or close<=0:
            return result
        idx=sessions.index(baseline)
        if idx+1>=len(sessions):
            return result
        today=sessions[idx+1].isoformat()
        if not live or any(q.get("symbol")!=sym or str(q.get("quote_at",""))[:10]!=today
                           or not math.isfinite(float(q["prev_close"]))
                           or abs(float(q["prev_close"])-close)>.005 for q in live):
            return result
        missing=[d.isoformat() for d in sessions if last<d<=baseline]
        result["missing_market_sessions"]=missing
        result["resume_date"]=today
        if not missing:
            return result
    except (ValueError,TypeError,KeyError,IndexError,OverflowError):
        return result
    result["status"]="UNVERIFIED_SUSPENSION"
    matching=[]
    conflicting=[]
    for e in events:
        if not isinstance(e,dict) or e.get("code")!=sym[2:] or e.get("scope")!="FULL_SESSION":
            continue
        try:
            begin,end,resume=(dt.date.fromisoformat(e[k]) for k in ("start_date","end_date","resume_date"))
            if not begin<=end<resume or begin>baseline or end<=last:
                continue
            if e.get("source")==OFFICIAL_SOURCE:
                if not (dt.date.fromisoformat(e["published_date"])<=begin
                        and str(e.get("source_url","")).startswith(("https://static.cninfo.com.cn/","https://disc.static.szse.cn/","https://www.sse.com.cn/"))):
                    continue
            elif e.get("source")==PROVIDER_SOURCE:
                if e.get("duration_label") not in ("停牌一天","停牌一日","连续停牌") or not e.get("queried_at"):
                    continue
                if e["duration_label"]!="连续停牌" and begin!=end:
                    continue
            else:
                continue
        except (ValueError,TypeError,KeyError):
            continue
        if (begin.isoformat(),end.isoformat(),resume.isoformat())!=(missing[0],missing[-1],today):
            conflicting.append(e)
        else:
            matching.append(e)
    if conflicting:
        result.update(status="CONFLICTING_SUSPENSION_EVIDENCE",conflicting_evidence=conflicting)
    elif matching:
        result.update(status="VERIFIED_FULL_SESSION_SUSPENSION",
                      evidence=next((e for e in matching if e["source"]==OFFICIAL_SOURCE),matching[0]))
    return result
