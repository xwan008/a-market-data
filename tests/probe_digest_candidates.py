"""Optional PR-only experiment. HTTP metadata in memory, aggregate output only."""
import datetime as dt
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from global_digest_research_material import clean, normalized, material, rss_title
from global_digest_snapshot_research import stamp
from global_digest_source_probe import LIMIT

RSS = "https://dedicated.wallstreetcn.com/rss.xml"
PAGES = {
    "ifeng": ("https://news.ifeng.com/", r"/c/[a-zA-Z0-9]+"),
    "zaobao": ("https://www.zaobao.com.sg/realtime", r"/[\w/-]+/story\d+-\d+"),
}
LOCAL = dt.timezone(dt.timedelta(hours=8))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    req = Request(url, headers={"User-Agent": "global-digest-collector"})
    with build_opener(NoRedirect).open(req, timeout=6) as response:
        raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("oversize")
    return raw


def published(value):
    """Accept publication timestamps only. No update, fetch or URL dates."""
    if not value:
        return None
    try:
        if re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", value):
            t = dt.datetime.fromisoformat(value)
            return t if t.tzinfo else t.replace(tzinfo=LOCAL)
        t = parsedate_to_datetime(value)
        return t if t.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


class Page(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.meta, self.links = {}, []
        self.feed(raw.decode("utf-8", "replace"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag == "meta" and a.get("content"):
            self.meta[(a.get("property") or a.get("name") or "").lower()] = a["content"]


def links(source, raw):
    root, pattern = PAGES[source]
    found = {}
    for href in Page(raw).links:
        url = urlsplit(urljoin(root, href))
        if (url.scheme == "https" and url.netloc == urlsplit(root).netloc
                and re.fullmatch(pattern, url.path)):
            found[url._replace(query="", fragment="").geturl()] = None
    return list(found)


def article(url, raw):
    meta = Page(raw).meta
    title = clean(meta.get("og:title"))
    abstract = clean(meta.get("og:description") or meta.get("description"))
    date = published(meta.get("article:published_time"))
    if date is None:
        match = re.search(rb'"datePublished"\s*:\s*"([^"]{10,50})"', raw)
        if match:
            date = published(match[1].decode("ascii", "replace"))
    return (url, title, abstract, date)


def rss_rows(raw):
    rows = []
    for item in ET.fromstring(raw).findall("channel/item"):
        title = rss_title(item.find("title")) or ""
        url = (item.findtext("link") or "").strip()
        if not re.fullmatch(r"https://wallstreetcn\.com/articles/\d+", url):
            url = ""
        rows.append((url, title, material(item, title)["text"], published(item.findtext("pubDate"))))
    return rows


def distinct_summary(title, summary):
    # A title echoed in the description or a short subscription prompt is not an abstract.
    text = normalized(summary)
    return len(text.replace(normalized(title), "")) >= 20 and not any(
        term in summary for term in ("请登录后阅读", "订阅后阅读", "请订阅以阅读全文"))


def identity(row):
    url, title, summary, _ = row
    # These three sites identify articles by path, not by tracking parameters.
    return url.split("?")[0].split("#")[0], normalized(title), normalized(summary)[:120]


def duplicate(key, seen):
    url, title, abstract = key
    for other_url, other_title, other_abstract in seen:
        if (url and url == other_url) or (title and title == other_title):
            return True
        if len(abstract) >= 40 and abstract == other_abstract:
            return True
    return False


def measure(rows, cutoff, baseline, combined):
    counts = Counter(dict.fromkeys(("urls", "titles", "times", "summaries", "in_window",
                                    "future", "valid", "unique", "new_vs_existing"), 0))
    local = set()
    for url, title, summary, published in rows:
        counts['urls'] += bool(url)
        counts['future'] += bool(published and published > cutoff)
        counts['titles'] += bool(normalized(title))
        counts['times'] += published is not None
        usable = distinct_summary(title, summary)
        counts['summaries'] += usable
        if not (published and cutoff - dt.timedelta(hours=12) < published <= cutoff):
            continue
        counts['in_window'] += 1
        if not (url and normalized(title) and usable):
            continue
        counts['valid'] += 1
        key = identity((url, title, summary, published))
        if duplicate(key, local):
            continue
        local.add(key)
        counts['unique'] += 1
        if not duplicate(key, baseline):
            counts['new_vs_existing'] += 1
            if not duplicate(key, combined):
                combined.add(key)
    return dict(counts), local


def collect(source):
    if source == 'wallstreetcn':
        rows = rss_rows(fetch(RSS))
        return rows, len(rows), Counter()
    urls = links(source, fetch(PAGES[source][0]))
    errors, rows = Counter(), []
    start = time.monotonic()
    for url in urls[:60]:
        if time.monotonic() - start > 140:
            errors["timeout_budget"] += 1
            break
        time.sleep(0.5)
        try:
            rows.append(article(url, fetch(url)))
        except (HTTPError, URLError, OSError, ValueError) as exc:
            errors[str(exc.code) if isinstance(exc, HTTPError) else type(exc).__name__] += 1
            if isinstance(exc, HTTPError) and exc.code in (401, 403, 429):
                break
    return rows, len(urls), errors


def main(snapshot):
    cutoff = stamp(snapshot["cutoff_at"])
    baseline = {identity((r["url"], r["title"], r["research_material"]["text"], None))
                for r in snapshot["current_window_feed_candidates"]}
    print("TRIAL_BASE", cutoff.isoformat(), "existing", len(baseline), flush=True)
    sources = ["wallstreetcn", *PAGES]
    samples = {name: [] for name in sources}
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        for index in range(1, 4):
            combined = set()
            jobs = {name: pool.submit(collect, name) for name in sources}
            for name, job in jobs.items():
                try:
                    rows, found, errors = job.result()
                except (OSError, ValueError, ET.ParseError) as exc:
                    print("TRIAL_FAILED", index, name, type(exc).__name__, getattr(exc, "code", None))
                    continue
                metrics, local = measure(rows, cutoff, baseline, combined)
                samples[name].append({key[0] for key in local})
                print("TRIAL", index, name, json.dumps(dict(
                    found=found, read=len(rows), errors=errors, **metrics), sort_keys=True), flush=True)
            print("TRIAL_COMBINED_NEW", index, len(combined), flush=True)
            if index < 3:
                time.sleep(10)
    for name, rounds in samples.items():
        if rounds:
            print("TRIAL_STABILITY", name, "readable_rounds", len(rounds),
                  "common_urls", len(set.intersection(*rounds)), "union_urls", len(set.union(*rounds)))


if __name__ == "__main__":
    main(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
