"""Read-only probe for Eastmoney name discovery; no production write."""
import json
import urllib.parse
import intraday_focus_trial as f

for name in ("印制电路板","通信线缆及配套","铜","炼油化工"):
    try:
        url="https://searchapi.eastmoney.com/api/suggest/get?"+urllib.parse.urlencode({"input":name,"type":"14","count":10,"token":"D43BF722C8E33BDC906FB84D85E326E8"})
        raw,t=f.p.get(url,referer="https://quote.eastmoney.com/")
        j=json.loads(raw)
        items=j.get("QuotationCodeTable",{}).get("Data") or []
        print("BOARD_DISCOVERY",json.dumps({"name":name,"rows":items,"received_at":t.isoformat()},ensure_ascii=False),flush=True)
    except Exception as e: print("BOARD_DISCOVERY",json.dumps({"name":name,"error":type(e).__name__+":"+str(e)[:100]},ensure_ascii=False),flush=True)
