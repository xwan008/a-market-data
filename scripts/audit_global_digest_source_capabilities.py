"""One-off, read-only source capability audit. Never emit article text or URLs."""
import concurrent.futures
import datetime as dt
import json
import re
import statistics
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from global_digest_source_probe import (
    NEWS_FEEDS, FED_PRESS_FEED, NBS, get, nbs_release_candidates,
    hot_aggregate, error_label,
)

FEEDS = {
    **{name: url for name, (url, _) in NEWS_FEEDS.items()},
    "fed_press_rss": FED_PRESS_FEED,
    "techmeme_rss": "https://www.techmeme.com/feed.xml",
    "hacker_news_rss": "https://news.ycombinator.com/rss",
    "ithome_rss": "https://www.ithome.com/rss/",
    "google_trends_us_rss": "https://trends.google.com/trending/rss?geo=US",
}
NS = "{http://purl.org/rss/1.0/modules/content/}"


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def clean(value):
    parser = Text()
    parser.feed(value or "")
    return " ".join(" ".join(parser.parts).split())


def normalized(value):
    return re.sub(r"[\W_]+", "", value.casefold())


def profile(items):
    lengths = []
    descriptions = encoded = distinct = substantial = encoded_long = timed = 0
    valid = set()
    recent = 0
    recent_distinct = 0
    now = dt.datetime.now(dt.timezone.utc)
    for item in items:
        title = clean(item.findtext("title"))
        desc = clean(item.findtext("description"))
        body = clean(item.findtext(NS+"encoded"))
        link = (item.findtext("link") or "").strip()
        if urlsplit(link).scheme in ("http", "https"):
            valid.add(link)
        descriptions += bool(desc)
        encoded += bool(body)
        encoded_long += len(body) >= 600
        d, t = normalized(desc), normalized(title)
        # Length and difference from title are only availability proxies,
        # not semantic quality, correctness, or permission to redistribute.
        extra = d.replace(t, "", 1) if t and t in d else d
        has_extra = bool(extra and d != t and len(extra) >= 30)
        distinct += has_extra
        substantial += has_extra and len(extra) >= 100
        lengths.append(len(desc))
        try:
            stamp = parsedate_to_datetime(item.findtext("pubDate") or "")
            if stamp.tzinfo:
                timed += 1
                if now-dt.timedelta(hours=12) < stamp <= now:
                    recent += 1
                    recent_distinct += has_extra
        except (ValueError, TypeError, OverflowError):
            pass
    return dict(items=len(items), distinct_links=len(valid), dated=timed,
                recent_12h=recent, recent_description_extra_30=recent_distinct,
                description_present=descriptions, description_extra_30=distinct,
                description_extra_100=substantial, description_median_chars=round(statistics.median(lengths)) if lengths else 0,
                encoded_present=encoded, encoded_600_chars=encoded_long)


def rss(name, url):
    try:
        raw, _ = get(url)
        root = ET.fromstring(raw)
        items = root.findall("./channel/item")
        if not items:
            return {"source": name, "status": "NO_RSS_ITEMS"}
        return {"source": name, "status": "OK", **profile(items[:100])}
    except Exception as exc:
        # Do not print exception messages that might contain raw source content.
        return {"source": name, "status": "FAILED", "error_type": type(exc).__name__,
                "http_status": getattr(exc, "code", None)}


def other(name, fn):
    try:
        data = fn()
        if name == "hot_aggregate":
            return {"source": name, "status": "OK", "counts": data["counts"],
                    "discussion_text_collected": False}
        return {"source": name, "status": "OK", "items": len(data["items"]),
                "article_text_collected": False}
    except Exception as exc:
        return {"source": name, "status": "FAILED", "error_type": type(exc).__name__,
                "http_status": getattr(exc, "code", None)}


def main():
    fixture = ET.fromstring("<channel><item><title>Headline</title><description>Headline</description></item><item><title>Other</title><description>"+("additional context " * 12)+"</description></item></channel>")
    check = profile(list(fixture))
    assert check["description_present"] == 2 and check["description_extra_100"] == 1
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(rss, n, u) for n, u in FEEDS.items()]
        jobs += [pool.submit(other, "nbs_release_candidates", nbs_release_candidates),
                 pool.submit(other, "hot_aggregate", hot_aggregate)]
        rows = [job.result() for job in jobs]
    for row in rows:
        print("SOURCE_AUDIT "+json.dumps(row, ensure_ascii=False, sort_keys=True))
    print("SOURCE_AUDIT_END "+str(len(rows)))


if __name__ == "__main__":
    main()
