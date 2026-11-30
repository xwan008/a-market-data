"""Public SW3 membership and batch-quote experiment. No portfolio or publication."""
import concurrent.futures as cf
import datetime as dt
import json
import re
import statistics
import time
from pathlib import Path
import urllib.parse
import on_demand_market_probe as p
import intraday_sw3 as sw
from probe_sw3_transport import context_with_intermediate, request

ROOT=Path(__file__).resolve().parents[1]
BATCH=50
SCOPE="provider_SW3_membership_candidate"

def emit(**data):
    print(json.dumps(data,ensure_ascii=False,allow_nan=False),flush=True)

def market_symbol(code):
    code=str(code).split(".")[0].zfill(6)
    if not re.fullmatch(r"\d{6}",code):
        raise ValueError("INVALID_CODE")
    if code.startswith(("60","68")): return "sh"+code
    if code.startswith(("00","30")): return "sz"+code
    if code.startswith(("4","8","92")): return "bj"+code
    raise ValueError("UNSUPPORTED_CODE")

def local_groups(root,codes):
    index=json.loads((root/"data/research/company_industry_index.json").read_text())
    groups={code:set() for code in codes}
    for ticker,row in index["companies"].items():
        code=row.get("sw_level3_code")
        if code in groups and row.get("mapping_status")=="mapped":
            try: groups[code].add(market_symbol(ticker))
            except ValueError: pass
    return groups, {k:index.get(k) for k in ("trade_date_reference","taxonomy","research_universe_rule","mapped_to_sw_level3_count","status")}

def official_members(ctx,index):
    url=sw.BASE+"details/component_stocks/?"+urllib.parse.urlencode({"swindexcode":index,"page":1,"page_size":10000})
    raw,received=request(url,ctx)
    body=json.loads(raw).get("data") or {}
    rows=body.get("results") or []
    if not rows: raise ValueError("EMPTY_OFFICIAL_MEMBERS")
    members={market_symbol(x["stockcode"]) for x in rows}
    count=body.get("count")
    if type(count) is not int or count!=len(rows) or len(members)!=len(rows):
        raise ValueError("MEMBER_COUNT_NOT_VERIFIED")
    return members,{"source":"swsresearch_component_stocks","count":count,"received_at":received.isoformat()}

def legu_members(index,name):
    # Optional probe-only HTML dependencies; no changes to production dependencies.
    import pandas as pd
    from io import StringIO
    url="https://legulegu.com/stockdata/index-composition?industryCode="+index+".SI"
    raw,received=p.get(url,referer="https://legulegu.com/")
    frame=pd.read_html(StringIO(raw),converters={"股票代码":str})[0]
    frame.columns=[re.sub(r"\s*\{.*","",str(x),flags=re.S).strip() for x in frame.columns]
    if not {"股票代码","申万3级"}<=set(frame.columns):
        raise ValueError("MEMBER_SCHEMA")
    if any(sw.normalize_name(x)!=name for x in frame["申万3级"]):
        raise ValueError("MEMBER_INDUSTRY_MISMATCH")
    members={market_symbol(str(x)) for x in frame["股票代码"]}
    if len(members)!=len(frame) or not members:
        raise ValueError("MEMBER_DUPLICATE_OR_EMPTY")
    return members,{"source":"legulegu_index_composition","count":len(members),"received_at":received.isoformat()}

def batch(provider,symbols):
    started=time.monotonic()
    url=("https://qt.gtimg.cn/q=" if provider=="tencent" else "https://hq.sinajs.cn/list=")+",".join(symbols)
    raw,received=p.get(url,"gb18030","https://gu.qq.com/" if provider=="tencent" else "https://finance.sina.com.cn/")
    parse=p.parse_tencent if provider=="tencent" else p.parse_sina
    quotes={}; rejected={}
    for sym in symbols:
        try:
            q=parse(raw,sym)
            stamp=dt.datetime.fromisoformat(q["quote_at"])
            quality=p.classify(stamp,received)
            if quality not in ("LIVE","CLOSE_TEST"):
                raise ValueError(quality)
            if p.number(q["volume_raw"])<=0:
                raise ValueError("NO_TRADED_VOLUME")
            quotes[sym]={**q,"quality":quality,"received_at":received.isoformat()}
        except (ValueError,TypeError,KeyError,IndexError) as e:
            rejected[sym]=str(e)[:80]
    return quotes,{"provider":provider,"requested":len(symbols),"valid":len(quotes),
                   "bytes":len(raw.encode("gb18030")),"elapsed_seconds":round(time.monotonic()-started,3),
                   "rejections":dict(sorted({k:list(rejected.values()).count(k) for k in set(rejected.values())}.items()))}

def get_quotes(provider,symbols):
    allq={}; stats=[]
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(batch,provider,symbols[i:i+BATCH]):symbols[i:i+BATCH] for i in range(0,len(symbols),BATCH)}
        for future,chunk in futures.items():
            try:
                q,m=future.result(); allq.update(q); stats.append(m)
            except Exception as e:
                stats.append({"provider":provider,"requested":len(chunk),"valid":0,"error":type(e).__name__+":"+str(e)[:100]})
    return allq,stats

def aggregate(members,quotes):
    valid=[q for s,q in quotes.items() if s in members]
    live=[q for q in valid if q["quality"]=="LIVE"]
    close=[q for q in valid if q["quality"]=="CLOSE_TEST"]
    rows=live if live else close
    changes=[q["change_pct"] for q in rows]
    n=len(changes)
    result={"members":len(members),"valid_quotes":n,"coverage_pct":round(100*n/len(members),2) if members else 0,
            "quality":"LIVE" if live else ("CLOSE_TEST" if close else "UNAVAILABLE")}
    if n:
        stamps=sorted(dt.datetime.fromisoformat(q["quote_at"]) for q in rows)
        result.update(quote_at_min=stamps[0].isoformat(),quote_at_max=stamps[-1].isoformat(),
                      quote_span_seconds=(stamps[-1]-stamps[0]).total_seconds(),
                      mean_pct=round(statistics.mean(changes),4),median_pct=round(statistics.median(changes),4),
                      up=sum(x>0 for x in changes),down=sum(x<0 for x in changes),flat=sum(x==0 for x in changes),
                      up_pct=round(100*sum(x>0 for x in changes)/n,2))
    return result

def main():
    # Fixed public research examples only; never read holdings for a PR test.
    specs={"S270202":("850822","印制电路板"),"S730205":("851025","通信线缆及配套"),
           "S240302":("850521","铜"),"S750301":("850231","炼油化工")}
    catalog=json.loads((ROOT/"data/research/intraday_sw3_index_catalog.json").read_text())["industries"]
    specs={code:(catalog[code]["index_code"],catalog[code]["name"]) for code in specs}
    local,meta=local_groups(ROOT,specs)
    emit(kind="local_mapping",metadata=meta,counts={k:len(v) for k,v in local.items()})
    ctx=context_with_intermediate()
    jobs={}; groups={}; started=time.monotonic()
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        for code,(idx,name) in specs.items():
            jobs[pool.submit(legu_members,idx,name)]=(code,"legu")
            if ctx:
                jobs[pool.submit(official_members,ctx,idx)]=(code,"official")
        for future,(code,provider) in jobs.items():
            try:
                members,info=future.result()
                groups.setdefault(code,{})[provider]=members
                emit(kind="membership",industry_code=code,**info,local_count=len(local[code]),
                     local_overlap=len(members&local[code]),outside_local_count=len(members-local[code]))
            except Exception as exc:
                emit(kind="membership",industry_code=code,source=provider,status="FAILED",error=type(exc).__name__+":"+str(exc)[:120])
    selected={}
    for code in specs:
        sources=groups.get(code,{})
        a=sources.get("official"); b=sources.get("legu")
        if a is not None and b is not None:
            emit(kind="membership_agreement",industry_code=code,official=len(a),legu=len(b),intersection=len(a&b),exact=a==b)
        members=a or b or local[code]
        selected[code]=(members,"official" if a else ("legu" if b else "local_main_board_subset"))
    symbols=sorted(set().union(*(members for members,src in selected.values())))
    emit(kind="membership_timing",elapsed_seconds=round(time.monotonic()-started,3),
         symbols=len(symbols),batches=(len(symbols)+BATCH-1)//BATCH)
    started=time.monotonic()
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        f=pool.submit(get_quotes,"tencent",symbols); g=pool.submit(get_quotes,"sina",symbols)
        tq,ts=f.result(); sq,ss=g.result()
    emit(kind="batch_quotes",elapsed_seconds=round(time.monotonic()-started,3),tencent=ts,sina=ss)
    cross=[abs(tq[s]["change_pct"]-sq[s]["change_pct"]) for s in tq.keys()&sq.keys()
           if abs((dt.datetime.fromisoformat(tq[s]["quote_at"])-dt.datetime.fromisoformat(sq[s]["quote_at"])).total_seconds())<=30]
    emit(kind="crosscheck",paired=len(cross),max_difference_pp=max(cross) if cross else None,
         median_difference_pp=statistics.median(cross) if cross else None)
    for code,(members,source) in selected.items():
        emit(kind="aggregate",industry_code=code,name=specs[code][1],membership_source=source,
             tencent=aggregate(members,tq),sina=aggregate(members,sq))

if __name__=="__main__":
    main()
