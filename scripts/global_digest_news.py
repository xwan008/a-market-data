"""Bounded public news metadata and official statistical releases."""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from global_digest_research_material import clean, normalized, plain_title, prefix, without_headline

WALLSTREET = "https://dedicated.wallstreetcn.com/rss.xml"
NBS_RELEASES = "nbs_release_candidates"
PAGES = {
    "ifeng_news": ("https://news.ifeng.com/", r"/c/[a-zA-Z0-9]+", "society_cn"),
    "zaobao_realtime": ("https://www.zaobao.com.sg/realtime", r"/[\w/-]+/story\d+-\d+", "society_intl"),
    NBS_RELEASES: ("https://www.stats.gov.cn/sj/zxfb/", r"/sj/zxfb/\d{6}/t\d{8}_\d+\.html", "macro_cn"),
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
    # Site-local clocks are UTC+8. Never infer from URL, update or fetch time.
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
        text, truncated = prefix(without_headline(title, clean(meta.get(field))))
        if distinct_summary(title, text):
            return {"url": url, "title": title, "provider_date_raw": date, "published_at": stamp,
                    "research_material": {"kind": "META_EXCERPT" if truncated else "META_DESCRIPTION",
                                          "text": text, "field": field, "truncated": truncated}}
    raise ValueError("SUMMARY")


def nbs_release(url, raw):
    """Require the release's own clock. Only retain a short official lead."""
    from lxml import etree, html

    try:
        doc = html.fromstring(raw, parser=html.HTMLParser(encoding="utf-8", no_network=True))
    except etree.ParserError as exc:
        raise ValueError("NBS_HTML") from exc
    meta = {(m.get("name") or m.get("property") or "").lower(): m.get("content").strip()
            for m in doc.xpath("//head/meta[@content]")}
    title = plain_title(meta.get("articletitle") or meta.get("og:title") or doc.findtext(".//title") or "")
    title = re.sub(r"\s*[-_]\s*国家统计局$", "", title).strip()
    if not title or title == "国家统计局":
        raise ValueError("NBS_TITLE")

    clocks = [meta.get(k) for k in ("pubdate", "article:published_time", "publishdate")]
    # The visible publication line may be the only field with minute precision.
    header = doc.xpath('//*[contains(@class,"time") or contains(@class,"date") or @id="pubtime"]')
    for el in header:
        # "update" also matches "date". A revision or linked teaser is not a release clock.
        if el.xpath("ancestor-or-self::a | ancestor::nav | .//a") or any(
                re.search(r"updat|modif|revis", node.get("class", "") + " " + node.get("id", ""), re.I)
                for node in el.xpath("ancestor-or-self::*")):
            continue
        value = " ".join(el.text_content().split())
        match = re.fullmatch(r"(?:发布时间[：:]\s*)?(\d{4}[-/]\d\d[-/]\d\d \d\d:\d\d(?::\d\d)?)", value)
        if match:
            clocks.append(match[1])
    stamps = [dt.datetime.fromisoformat(stamp).astimezone(LOCAL)
              for v in clocks if v and (stamp := published(v.replace("/", "-")))]
    if len({t.replace(second=0, microsecond=0) for t in stamps}) != 1:
        raise ValueError("NBS_TIME")

    fields = [(k, clean(meta.get(k))) for k in ("og:description", "description")]
    # Avoid navigation, related headlines, notes and numeric table cells.
    for p in doc.xpath('//article//p | //div[contains(@class,"TRS_") or contains(@class,"trs_editor")'
                       ' or @id="zoom"]//p'):
        if p.xpath("ancestor::table | .//a"):
            continue
        lead = " ".join(p.text_content().split())
        if distinct_summary(title, lead):
            fields.append(("official_lead", lead))
            break
    for field, value in fields:
        text, truncated = prefix(without_headline(title, value))
        if distinct_summary(title, text):
            official = field == "official_lead"
            return {"url": url, "title": title, "published_at": stamps[0].isoformat(),
                    "research_material": {"kind": "OFFICIAL_EXCERPT" if official else
                                          "META_EXCERPT" if truncated else "META_DESCRIPTION",
                                          "text": text, "field": field, "truncated": truncated or official}}
    raise ValueError("NBS_SUMMARY")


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
            items.append(nbs_release(url, raw) if source == NBS_RELEASES else article(url, raw))
        except ValueError as exc:
            counts["incomplete"] += 1
            if source == NBS_RELEASES:
                error = str(exc) if str(exc) in {"NBS_TIME", "NBS_SUMMARY", "NBS_TITLE"} else "NBS_HTML"
    counts["complete"] = len(items)
    # Missing official release metadata is also a coverage gap.
    counts["limited"] = bool(error)
    if not items and not error:
        error = "NO_VALID_METADATA"
    return {"source_url": root, "items": items, "count": len(items), "coverage": counts, "error": error}
