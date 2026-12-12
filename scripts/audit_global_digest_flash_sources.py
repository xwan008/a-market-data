"""Read-only one-shot audit of candidate official feeds; aggregate output only."""
import datetime as dt
import json
import re
import statistics
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from audit_global_digest_source_capabilities import clean
from global_digest_source_probe import get

FEEDS = {
    "36kr_flash": "https://36kr.com/feed-newsflash",
    "bls_latest": "https://www.bls.gov/feed/bls_latest.rss",
    "bea_news": "https://apps.bea.gov/rss/rss.xml",
    "eurostat_news": "https://ec.europa.eu/eurostat/en/search?_estatsearchportlet_WAR_estatsearchportlet_collection=CAT_EURNEW&p_p_id=estatsearchportlet_WAR_estatsearchportlet&p_p_lifecycle=2&p_p_mode=view&p_p_resource_id=atom&p_p_state=maximized",
    "nasa_news": "https://www.nasa.gov/news-release/feed/",
    "ithome_control": "https://www.ithome.com/rss/",
    "huxiu_control": "https://rss.huxiu.com/",
}
def local(node):
    return node.tag.rsplit("}",1)[-1]

def field(item,*names):
    for name in names:
        for n in item:
            if local(n)==name:
                if name=="link" and n.get("href"):
                    if n.get("rel","alternate")=="alternate":
                        return n.get("href")
                    continue
                return "".join(n.itertext())
    return ""

def date(value):
    for parse in (parsedate_to_datetime,lambda s:dt.datetime.fromisoformat(s.replace("Z","+00:00"))):
        try:
            d=parse(value)
            if d.tzinfo:
                return d.astimezone(dt.timezone.utc)
        except (ValueError,TypeError,OverflowError):
            pass
    return None

def norm(s):
    return re.sub(r"[\W_]+","",s.casefold())

def measure(raw,now):
    root=ET.fromstring(raw)
    rows=[n for n in root.iter() if local(n) in {"item","entry"}]
    if not rows:
        raise ValueError("NO_FEED_ITEMS")
    valid=[]
    for item in rows:
        title=clean(field(item,"title"))
        desc=clean(field(item,"description","summary","encoded","content"))
        url=field(item,"link").strip()
        published=date(field(item,"pubDate","published","date","updated"))
        if not title or urlsplit(url).scheme not in {"https","http"} or not urlsplit(url).hostname:
            continue
        extra=norm(desc)
        t=norm(title)
        if t and t in extra:
            extra=extra.replace(t,"",1)
        valid.append((published,len(desc),len(extra),url,title))
    recent=[x for x in valid if x[0] and now-dt.timedelta(hours=12)<x[0]<=now]
    day=[x for x in valid if x[0] and now-dt.timedelta(hours=24)<x[0]<=now]
    week=[x for x in valid if x[0] and now-dt.timedelta(days=7)<x[0]<=now]
    def stats(items):
        lengths=[x[1] for x in items]
        return {"count":len(items),"median_chars":statistics.median(lengths) if lengths else None,
                "extra_30":sum(x[2]>=30 for x in items),"extra_100":sum(x[2]>=100 for x in items),
                "at_most_300":sum(0<x[1]<=300 for x in items),"chars_capped_300":sum(min(x[1],300) for x in items)}
    dates=[x[0] for x in valid if x[0]]
    return {"raw_items":len(rows),"valid_items":len(valid),"dated_items":len(dates),
            "unique_url_title":len({(x[3],x[4]) for x in valid}),
            "latest_age_hours":round((now-max(dates)).total_seconds()/3600,2) if dates else None,
            "all":stats(valid),"12h":stats(recent),"24h":stats(day),"7d":stats(week)}

def run(pair):
    name,url=pair
    try:
        raw,_=get(url)
        return {"source":name,"status":"OK",**measure(raw,dt.datetime.now(dt.timezone.utc))}
    except Exception as exc:
        return {"source":name,"status":"FAILED","error_type":type(exc).__name__,"http_status":getattr(exc,"code",None)}

def main():
    fixture=b'<rss><channel><item><title>Test</title><link>https://example.org/1</link><description>Test additional source details.</description><pubDate>Sat, 12 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>'
    assert measure(fixture,dt.datetime(2026,12,12,11,tzinfo=dt.timezone.utc))["12h"]["count"]==1
    with ThreadPoolExecutor(max_workers=5) as pool:
        result=list(pool.map(run,FEEDS.items()))
    for row in result:
        print("FLASH_AUDIT "+json.dumps(row,sort_keys=True))
    print("FLASH_TOTAL "+json.dumps({"ok":sum(x["status"]=="OK" for x in result),"total":len(result)}))
    if not any(x["status"]=="OK" for x in result):
        raise SystemExit("NO_ACCESSIBLE_FEEDS")

if __name__=="__main__":
    main()
