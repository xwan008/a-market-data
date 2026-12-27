"""Additional sources. Read only a site's public feed or article metadata."""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from global_digest_research_material import clean, normalized, plain_title, prefix

WALLSTREET = "https://dedicated.wallstreetcn.com/rss.xml"
PAGES = {
    "ifeng_news": ("https://news.ifeng.com/", r"/c/[a-zA-Z0-9]+", "society_cn"),
    "zaobao_realtime": ("https://www.zaobao.com.sg/realtime", r"/[\w/-]+/story\d+-\d+", "society_intl"),
}
LOCAL = dt.timezone(dt.timedelta(hours=8))
PAGE_LIMIT = 60
SOURCE_SECONDS = 90


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    req = Request(url, headers={"User-Agent": "global-digest-collector"})
    limit = 4 * 1024 * 1024
    with build_opener(NoRedirect).open(req, timeout=6) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("RESPONSE_TOO_LARGE")
    return raw


class Page(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.meta, self.links, self.articles = {}, [], []
        self.json_ld = False
        self.feed(raw.decode("utf-8", "replace"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.json_ld = (a.get("type") or "").lower() == "application/ld+json"
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag == "meta" and a.get("content"):
            self.meta[(a.get("property") or a.get("name") or "").lower()] = a["content"]

    def handle_endtag(self, tag):
        if tag == "script":
            self.json_ld = False

    def handle_data(self, data):
        if not self.json_ld:
            return
        try:
            obj = json.loads(data)
        except (ValueError, RecursionError):
            return
        # Only top-level article entities, never nested recommendations.
        for node in obj if isinstance(obj, list) else [obj]:
            if isinstance(node, dict):
                self.articles.append(node)
                if isinstance(node.get("@graph"), list):
                    self.articles.extend(node["@graph"])

    def publication_date(self, url, title):
        direct = self.meta.get("article:published_time")
        if direct:
            return direct
        dates = set()
        for node in self.articles:
            if not isinstance(node, dict) or node.get("@type") not in ("Article", "NewsArticle", "ReportageNewsArticle"):
                continue
            link = node.get("url") or node.get("mainEntityOfPage")
            if isinstance(link, dict):
                link = link.get("@id")
            if link:
                if not isinstance(link, str) or link.split("?")[0].split("#")[0].rstrip("/") != url.rstrip("/"):
                    continue
            elif normalized(str(node.get("headline", ""))) != normalized(title):
                continue
            date = node.get("datePublished")
            if isinstance(date, str) and published(date):
                dates.add(date)
        return dates.pop() if len(dates) == 1 else None


def links(source, raw):
    root, pattern, _ = PAGES[source]
    found = {}
    for href in Page(raw).links:
        try:
            url = urlsplit(urljoin(root, href))
        except ValueError:
            continue
        if (url.scheme == "https" and url.netloc == urlsplit(root).netloc
                and re.fullmatch(pattern, url.path)):
            found[url._replace(query="", fragment="").geturl()] = None
    return list(found)


def published(value):
    # Both site-local clocks are UTC+8. Never infer from URL, update or fetch time.
    if not value or not re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", value):
        return None
    try:
        t = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=LOCAL)).isoformat()


def distinct_summary(title, summary):
    return len(normalized(summary).replace(normalized(title), "")) >= 20 and not any(
        term in summary for term in ("请登录后阅读", "订阅后阅读", "请订阅以阅读全文"))


def article(url, raw):
    page = Page(raw)
    meta = page.meta
    title = plain_title(meta.get("og:title", ""))
    if not title:
        raise ValueError("TITLE")
    date = page.publication_date(url, title)
    stamp = published(date)
    if not stamp:
        raise ValueError("TIME")
    for field in ("og:description", "description"):
        text, truncated = prefix(clean(meta.get(field)))
        if distinct_summary(title, text):
            return {"url": url, "title": title, "provider_date_raw": date, "published_at": stamp,
                    "research_material": {"kind": "META_EXCERPT" if truncated else "META_DESCRIPTION",
                                          "text": text, "field": field, "truncated": truncated}}
    raise ValueError("SUMMARY")


def failure_code(exc):
    """Keep a short reason without passing provider text to the digest."""
    if isinstance(exc, HTTPError):
        return f"HTTP_{exc.code}"
    if isinstance(exc, URLError):
        exc = exc.reason
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, ValueError):
        return "INVALID_RESPONSE"
    return "REQUEST_FAILED"


def page_feed(source):
    root = PAGES[source][0]
    urls = links(source, fetch(root))
    if not urls:
        raise ValueError("NO_NEWS_LINKS")
    # Bound network work independently of editorial quotas. Spread requests
    # across the index if it grows, rather than taking the latest headlines.
    sample = urls if len(urls) <= PAGE_LIMIT else [
        urls[round(i * (len(urls)-1) / (PAGE_LIMIT-1))] for i in range(PAGE_LIMIT)]
    deadline = time.monotonic() + SOURCE_SECONDS
    items = []
    counts = {"links": len(urls), "sampled": len(sample), "attempted": 0, "errors": 0, "incomplete": 0}
    error = None
    for url in sample:
        if time.monotonic() >= deadline:
            error = "TIME_LIMIT"
            break
        time.sleep(0.5)
        counts["attempted"] += 1
        try:
            raw = fetch(url)
        except (OSError, ValueError) as exc:
            counts["errors"] += 1
            error = failure_code(exc)
            if isinstance(exc, HTTPError) and exc.code in (401, 403, 429):
                break
            continue
        try:
            items.append(article(url, raw))
        except ValueError:
            counts["incomplete"] += 1
    counts["complete"] = len(items)
    # Only interruptions within the planned sample indicate partial collection.
    counts["limited"] = bool(error)
    if not items and not error:
        error = "NO_VALID_METADATA"
    return {"source_url": root, "items": items, "count": len(items), "coverage": counts, "error": error}
