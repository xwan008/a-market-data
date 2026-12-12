"""Audit progressive reading budgets on live RSS descriptions, not full articles.

Only aggregate counts and lengths leave the runner. No source text, excerpts,
links, API keys, or article bodies are emitted or persisted. Numeric matches
are a weak lexical proxy, never a semantic-quality metric.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from audit_global_digest_source_capabilities import FEEDS, clean, normalized
from audit_global_digest_extraction import recent, claim_candidates
from global_digest_source_probe import get

BUDGETS = (100, 300, 500, 1000)
BOUNDARY = re.compile(r"[。！？；\n]|[.!?;](?=\s|$)")
NUMBER_UNIT = re.compile(
    r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|％|个百分点|基点|万亿元|亿元|万元|万台|万部|万件|亿人|万人|"
    r"billion\b|million\b|trillion\b|percent\b|basis points\b)"
    r"|[$€£¥]\s*\d[\d,]*(?:\.\d+)?", re.I
)
# Chinese often directly precedes numbers; the lookbehind above would exclude
# them, so use a separate matcher for Chinese quantities.
CN_NUMBER = re.compile(r"(?<![\d.])[-+]?\d[\d,]*(?:\.\d+)?\s*(?:%|％|个百分点|基点|万亿元|亿元|万元|万台|万部|万件|亿人|万人)")

def signals(text):
    return {re.sub(r"[\s,]", "", m.group()).lower().replace("％","%")
            for rx in (NUMBER_UNIT, CN_NUMBER) for m in rx.finditer(text)}

def prefix(text, budget):
    if len(text) <= budget:
        return text
    # Prefer the last sentence boundary when it uses >= 60% of the budget.
    # Otherwise take a hard prefix and explicitly retain truncation metadata.
    ends = [m.end() for m in BOUNDARY.finditer(text[:budget])]
    end = ends[-1] if ends and ends[-1] >= budget*.6 else budget
    return text[:end].rstrip()

def measure(items, now):
    baseline = Counter()
    lengths = {str(b): Counter() for b in BUDGETS}
    for item in items:
        if not recent(item, now):
            continue
        title = clean(item.findtext("title"))
        desc = clean(item.findtext("description"))
        baseline["items"] += 1
        baseline["title_chars"] += len(title)
        baseline["description_chars"] += len(desc)
        baseline["nonempty_description_items"] += bool(desc)
        t,d = normalized(title),normalized(desc)
        extra = d.replace(t,"",1) if t and t in d else d
        baseline["description_extra_30_items"] += bool(d != t and len(extra)>=30)
        new = signals(desc)-signals(title)
        claims = claim_candidates(desc)-claim_candidates(title)
        baseline["new_numeric_signal_items"] += bool(new)
        baseline["new_numeric_signals"] += len(new)
        baseline["new_metric_claim_candidates"] += len(claims)
        for b in BUDGETS:
            p=prefix(desc,b)
            row=lengths[str(b)]
            row["description_chars"] += len(p)
            row["truncated_items"] += len(p)<len(desc)
            row["hard_cut_items"] += len(p)<len(desc) and not BOUNDARY.search(p[-1:] or " ")
            pn=normalized(p)
            px=pn.replace(t,"",1) if t and t in pn else pn
            row["description_extra_30_items"] += bool(pn!=t and len(px)>=30)
            matched = new & signals(p)
            row["retained_new_numeric_signals"] += len(matched)
            row["all_new_numeric_signals_retained_items"] += bool(new) and matched==new
            row["retained_metric_claim_candidates"] += len(claims & claim_candidates(p))
    return {"baseline":dict(baseline), "budgets":{b:dict(v) for b,v in lengths.items()}}

def run(name,url):
    try:
        raw,_=get(url)
        items=ET.fromstring(raw).findall("./channel/item")
        if not items:
            return {"source":name,"status":"NO_RSS_ITEMS"}
        return {"source":name,"status":"OK",**measure(items[:100],dt.datetime.now(dt.timezone.utc))}
    except Exception as exc:
        return {"source":name,"status":"FAILED","error_type":type(exc).__name__,"http_status":getattr(exc,"code",None)}

def self_test():
    assert prefix("甲"*70+"。"+"乙"*100,100)=="甲"*70+"。"
    assert len(prefix("甲"*300,100))==100
    assert "10%" in signals("增长10%")
    assert "20亿元" in signals("营收20亿元")
    assert "$30" in signals("raised $30 million")
    item=ET.fromstring("<item><title>营收增长10%</title><description>"+("说明"*100)+"，净利润增长20%</description><pubDate>Sat, 12 Dec 2026 10:00:00 +0000</pubDate></item>")
    out=measure([item],dt.datetime(2026,12,12,11,tzinfo=dt.timezone.utc))
    assert out["baseline"]["new_numeric_signals"]==1
    assert out["budgets"]["100"]["retained_new_numeric_signals"]==0
    assert out["budgets"]["300"]["retained_new_numeric_signals"]==1

def main():
    self_test()
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(lambda pair:run(*pair), FEEDS.items()))
    total=Counter()
    budgets={str(b):Counter() for b in BUDGETS}
    for row in rows:
        print("PREFIX_AUDIT "+json.dumps(row,ensure_ascii=False,sort_keys=True))
        if row["status"]=="OK":
            total.update(row["baseline"])
            for b in budgets:
                budgets[b].update(row["budgets"][b])
    print("PREFIX_TOTAL "+json.dumps({"ok_sources":sum(r["status"]=="OK" for r in rows),"baseline":dict(total),"budgets":{b:dict(v) for b,v in budgets.items()}},sort_keys=True))

if __name__=="__main__":
    main()
