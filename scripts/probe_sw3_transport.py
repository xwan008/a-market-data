"""Public transport diagnostics only. No portfolio, production publication or insecure quote requests."""
import concurrent.futures as cf
import hashlib
import json
import ssl
import urllib.request
import urllib.error
import urllib.parse
import re
import on_demand_market_probe as p
import intraday_sw3 as sw

CA_SHA="05dc9edc0fddfa975a1432ef806ec780078b5362ad45af76db15c907630db25d"
CA_FILE="GeoTrustG2TLSCNRSA4096SHA2562022CA1.crt"

def emit(**data):
    print(json.dumps(data,ensure_ascii=False),flush=True)

def request(url,context=None,encoding="utf-8",referer=sw.REF):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":referer,"Cache-Control":"no-cache"})
    with urllib.request.urlopen(req,timeout=5,context=context) as res:
        if urllib.parse.urlsplit(res.geturl()).scheme!="https":
            raise ValueError("INSECURE_REDIRECT")
        return res.read(4_000_000).decode(encoding),p.now()

def context_with_intermediate():
    # Only add this independently identified intermediate; retain normal root, host and expiration checks.
    for host in ("cacerts.digicert.cn","cacerts.digicert.com"):
        try:
            with urllib.request.urlopen("https://"+host+"/"+CA_FILE,timeout=5) as response:
                raw=response.read(16000)
            if hashlib.sha256(raw).hexdigest()!=CA_SHA:
                emit(probe="ca",host=host,status="FINGERPRINT_MISMATCH")
                continue
            ctx=ssl.create_default_context()
            if hasattr(ssl,"VERIFY_X509_PARTIAL_CHAIN"):
                ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
            ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(raw))
            emit(probe="ca",host=host,status="INTERMEDIATE_LOADED",fingerprint=CA_SHA)
            return ctx
        except Exception as exc:
            emit(probe="ca",host=host,status="FAILED",error=error(exc))
    return None

def error(exc):
    reason=getattr(exc,"reason",exc)
    if isinstance(reason,ssl.SSLCertVerificationError):
        return "TLS_VERIFY:"+str(reason.verify_code)+":"+reason.verify_message
    return type(exc).__name__+":"+str(exc)[:160]

def official(host,ctx,label,code,name):
    url="https://"+host+"/institute-sw/api/index_publish/details/timelines/?"+urllib.parse.urlencode({"swindexcode":code})
    try:
        txt,received=request(url,ctx)
        data=json.loads(txt)
        if not isinstance(data.get("data"),list):
            raise ValueError("NO_TIMELINE_LIST")
        records=data["data"]
        samples=[{k:x.get(k) for k in ("l1","l2","l8","trading_date","trading_time")}
                 for x in (records[:1]+records[-1:] if len(records)>1 else records) if isinstance(x,dict)]
        emit(probe="timeline_raw",host=host,transport=label,code=code,rows=len(records),samples=samples,
             received_at=received.isoformat(),provider_code=data.get("code"),provider_success=data.get("success"))
        row=sw.parse_timeline(records,received,code,name)
        emit(probe=label,host=host,code=code,status="RECEIVED",quality=row["quality"],
             points=len(row["points"]),quote_at=row["quote_at"],received_at=row["received_at"])
    except Exception as exc:
        emit(probe=label,host=host,code=code,status="FAILED",error=error(exc))

def alternate(provider,code,name):
    try:
        if provider=="sina":
            sym="sh"+code
            text,received=request("https://hq.sinajs.cn/list="+sym,encoding="gb18030",referer="https://finance.sina.com.cn/")
            m=re.search(r'="([^"]*)"',text)
            if not m or not m.group(1):
                raise ValueError("EMPTY_QUOTE")
            row=p.parse_sina(text,sym)
        elif provider=="tencent":
            sym="sh"+code
            text,received=request("https://qt.gtimg.cn/q="+sym,encoding="gb18030",referer="https://gu.qq.com/")
            row=p.parse_tencent(text,sym)
        else:
            params={"secid":"2."+code,"fields":"f57,f58,f43,f60,f86","fltt":"2"}
            text,received=request("https://push2.eastmoney.com/api/qt/stock/get?"+urllib.parse.urlencode(params),referer="https://quote.eastmoney.com/")
            data=json.loads(text).get("data")
            if not isinstance(data,dict) or str(data.get("f57"))!=code:
                raise ValueError("NO_MATCHING_INDEX")
            row={"name":data.get("f58"),"price":p.number(data["f43"]),"prev_close":p.number(data["f60"]),
                 "quote_at":p.dt.datetime.fromtimestamp(p.number(data["f86"]),p.TZ).isoformat()}
        if sw.normalize_name(row["name"])!=name:
            raise ValueError("INDEX_NAME_MISMATCH")
        stamp=p.dt.datetime.fromisoformat(row["quote_at"])
        emit(probe=provider,code=code,status="IDENTITY_MATCHED",quality=p.classify(stamp,received),
             quote_at=row["quote_at"],received_at=received.isoformat())
    except Exception as exc:
        emit(probe=provider,code=code,status="FAILED",error=error(exc))

def official_metadata(ctx,code,name):
    try:
        url=sw.BASE+"trend/?"+urllib.parse.urlencode({"swindexcode":code,"period":"DAY"})
        text,received=request(url,ctx)
        data=json.loads(text).get("data")
        rows=data if isinstance(data,list) else []
        tail=[{k:x.get(k) for k in ("swindexcode","bargaindate","closeindex")} for x in rows[-2:] if isinstance(x,dict)]
        emit(probe="official_daily",code=code,rows=len(rows),samples=tail,received_at=received.isoformat())
    except Exception as exc:
        emit(probe="official_daily",code=code,status="FAILED",error=error(exc))

def official_level3_list(ctx):
    try:
        url=sw.BASE+"current/?"+urllib.parse.urlencode({"page":1,"page_size":10,"indextype":"三级行业"})
        text,received=request(url,ctx)
        data=json.loads(text).get("data") or {}
        rows=data.get("results") or []
        emit(probe="official_level3_current",count=data.get("count"),rows=len(rows),
             samples=[{k:x.get(k) for k in ("swindexcode","swindexname","l3","l8")} for x in rows[:3]],
             received_at=received.isoformat())
    except Exception as exc:
        emit(probe="official_level3_current",status="FAILED",error=error(exc))

def main():
    specs=[("850822","印制电路板"),("851025","通信线缆及配套")]
    ctx=context_with_intermediate()
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        tasks=[]
        for code,name in specs:
            for host in ("www.swsresearch.com","swsresearch.com"):
                tasks.append(pool.submit(official,host,None,"default_tls",code,name))
                if ctx:
                    tasks.append(pool.submit(official,host,ctx,"completed_chain",code,name))
            for provider in ("sina","tencent","eastmoney"):
                tasks.append(pool.submit(alternate,provider,code,name))
        if ctx:
            tasks.append(pool.submit(official,"www.swsresearch.com",ctx,"positive_control", "801010","农林牧渔"))
            tasks.append(pool.submit(official_level3_list,ctx))
            for code,name in specs+[("801010","农林牧渔")]:
                tasks.append(pool.submit(official_metadata,ctx,code,name))
        for future in tasks:
            future.result()

if __name__=="__main__":
    main()
