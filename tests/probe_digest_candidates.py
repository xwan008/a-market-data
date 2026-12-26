"""Read-only PR trial. Print counts only, never article text."""
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from global_digest_source_probe import get, parse_rss_candidates

SOURCES = {
    "wallstreetcn": "https://dedicated.wallstreetcn.com/rss.xml",
    "ifeng": "https://news.ifeng.com/",
    "zaobao": "https://www.zaobao.com.sg/realtime",
}

for source, url in SOURCES.items():
    try:
        raw, kind = get(url)
        print(source, len(raw), kind)
        if source == "wallstreetcn":
            root = ET.fromstring(raw)
            print("RSS", len(root.findall("channel/item")), Counter(
                c.tag for item in root.findall("channel/item") for c in item
                if c.tag in ("title", "pubDate", "description", "link", "{http://purl.org/rss/1.0/modules/content/}encoded")))
            rows = parse_rss_candidates(raw,url)["items"]
            print("parsed",len(rows),sum(bool(r["research_material"]["text"]) for r in rows))
            continue
        doc = raw.decode('utf-8', 'replace')
        links = dict.fromkeys(urljoin(url, path) for path in re.findall(r'href=["\x27]([^"\x27]+)["\x27]', doc))
        links = [link for link in links if link.startswith('https://'+urlsplit(url).netloc+'/')
                 and re.fullmatch(r'/c/[a-zA-Z0-9]+' if source == 'ifeng' else r'/[\w/-]+/story\d+-\d+',urlsplit(link).path)]
        print(source, "article links",len(links), "structure", {k:doc.count(k) for k in
              ['__NEXT_DATA__','__INITIAL_STATE__','publishTime','publish_time','summary','description','/c/','/story20','datePublished','datetime=','publish_date']})
        for link in links[:2]:
            doc = get(link)[0].decode('utf-8', 'replace')
            print(source, "article",len(doc), {k:doc.count(k) for k in
                  ['og:title','name="description"','og:description','article:published_time','datePublished','publishTime','publish_time','datetime=','publish_date','publishDate','publishedTime','pubtime','og:release_date','og:pubtime','og:published_time']})
    except HTTPError as exc:
        print(source, "HTTP", exc.code)
    except Exception as exc:
        print(source, type(exc).__name__)
