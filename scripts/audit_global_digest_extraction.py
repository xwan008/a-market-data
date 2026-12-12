"""Measure deterministic extraction on live feeds; no article content is persisted.

A matching number is a claim candidate, not a verified fact or a summary.
Only counters leave the runner. The experiment does not change production.
"""
from __future__ import annotations
import concurrent.futures
import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from audit_global_digest_source_capabilities import FEEDS, clean, normalized
from global_digest_source_probe import get

# Keep the vocabulary deliberately narrow and require a named metric, an
# explicit relation and a unit. Never infer a subject, period or currency.
METRICS = {
    "cpi": r"居民消费价格指数|居民消费价格|CPI|consumer price index",
    "ppi": r"工业生产者出厂价格指数|PPI|producer price index",
    "gdp": r"国内生产总值|GDP|gross domestic product",
    "unemployment": r"失业率|unemployment rate",
    "policy_rate": r"联邦基金利率|基准利率|政策利率|federal funds rate|policy rate|benchmark interest rate",
    "revenue": r"营业收入|营收|revenue",
    "net_profit": r"净利润|net profit|net income",
    "shipments": r"出货量|shipments",
    "market_share": r"市场份额|market share",
}
RELATIONS = {
    "increase_by": r"同比增长|同比上升|同比上涨|环比增长|环比上升|增长|上升|上涨|increased by|rose by|grew by|up by",
    "decrease_by": r"同比下降|同比下跌|环比下降|环比下跌|下降|下跌|减少|decreased by|fell by|declined by|down by",
    "level": r"达到|为|升至|降至|录得|reported at|stood at|rose to|fell to|was|is|of",
}
NUM = r"(?P<value>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>个百分点|基点|%|％|万亿元|亿元|万元|万台|万颗|万部|万件|亿台|台|颗|部|million units|billion units|basis points|percentage points|percent)"
PATTERNS = [(metric, relation, re.compile(r"(?:"+m+r")\s*(?:"+rel+r")\s*"+NUM,re.I))
            for metric,m in METRICS.items() for relation,rel in RELATIONS.items()]

def claim_candidates(text):
    result = set()
    for metric, relation, pattern in PATTERNS:
        for match in pattern.finditer(text):
            # An exact narrow match still lacks subject, attribution and time.
            result.add((metric, relation, match["value"], match["unit"].lower().replace("％","%")))
    return result

class Anchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls = set()
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            url = dict(attrs).get("href") or ""
            parsed = urlsplit(url)
            if parsed.scheme in ("https","http") and parsed.hostname:
                self.urls.add(url)

def links(value):
    p = Anchors()
    p.feed(value or "")
    return p.urls

def recent(item, now):
    try:
        date = parsedate_to_datetime(item.findtext("pubDate") or "")
        return date.tzinfo is not None and now-dt.timedelta(hours=12) < date <= now
    except (TypeError, ValueError, OverflowError):
        return False

def measure(name, items, now):
    counts = Counter()
    metrics = Counter()
    for item in items:
        if not recent(item, now):
            continue
        counts["recent_items"] += 1
        title = clean(item.findtext("title"))
        raw = item.findtext("description") or ""
        desc = clean(raw)
        t, d = normalized(title), normalized(desc)
        extra = d.replace(t,"",1) if t and t in d else d
        if d != t and len(extra) >= 30:
            counts["description_with_extra_text"] += 1
        title_claims = claim_candidates(title)
        desc_claims = claim_candidates(desc)
        new = desc_claims-title_claims
        if title_claims:
            counts["title_claim_candidate_items"] += 1
        if new:
            counts["additional_claim_candidate_items"] += 1
            counts["additional_claim_candidates"] += len(new)
            metrics.update(x[0] for x in new)
        if title_claims or new:
            counts["any_claim_candidate_items"] += 1
        # Source-specific structured fields; only count potential link paths.
        if name == "techmeme_rss":
            external = {u for u in links(raw) if not (urlsplit(u).hostname or "").lower().endswith("techmeme.com")}
            if external:
                counts["items_with_external_link_candidates"] += 1
        if name == "hacker_news_rss":
            candidates = links(raw) | {item.findtext("comments") or ""}
            if any(urlsplit(u).hostname == "news.ycombinator.com" and urlsplit(u).path == "/item" for u in candidates):
                counts["items_with_discussion_link"] += 1
        if name == "google_trends_us_rss":
            nested = [e for e in item.iter() if e.tag.split("}")[-1] == "news_item"]
            usable = [e for e in nested if any(c.tag.split("}")[-1] == "news_item_url" and urlsplit(c.text or "").scheme in ("http","https") for c in e)]
            if usable:
                counts["items_with_related_news_links"] += 1
                counts["related_news_link_candidates"] += len(usable)
    return {"source":name, "status":"OK", **dict(counts), "additional_metrics":dict(metrics)}

def run(name,url):
    try:
        raw,_ = get(url)
        items=ET.fromstring(raw).findall("./channel/item")
        if not items:
            return {"source":name,"status":"NO_RSS_ITEMS"}
        return measure(name, items[:100], dt.datetime.now(dt.timezone.utc))
    except Exception as exc:
        return {"source":name,"status":"FAILED","error_type":type(exc).__name__,"http_status":getattr(exc,"code",None)}

def self_test():
    assert ("cpi","increase_by","2.5","%") in claim_candidates("居民消费价格指数同比上涨2.5%")
    assert ("revenue","increase_by","15","percent") in claim_candidates("revenue rose by 15 percent")
    assert not claim_candidates("GDP report is scheduled for December 15")
    assert not claim_candidates("CPI may increase 2.5%")
    assert not claim_candidates("15% of surveyed companies reported revenue")
    item=ET.fromstring('<item><title>营收增长10%</title><description>营收增长10%，净利润增长20%</description><pubDate>Sat, 12 Dec 2026 10:00:00 +0000</pubDate></item>')
    out=measure("fixture",[item],dt.datetime(2026,12,12,11,tzinfo=dt.timezone.utc))
    assert out["additional_claim_candidates"]==1 and out["additional_metrics"]=={"net_profit":1}

def main():
    self_test()
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(lambda pair:run(*pair), FEEDS.items()))
    for row in results:
        print("EXTRACTION_AUDIT "+json.dumps(row,ensure_ascii=False,sort_keys=True))
    print("EXTRACTION_AUDIT_END "+str(len(results)))

if __name__=="__main__":
    main()
