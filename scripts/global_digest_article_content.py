"""Fetch and quality-check article bodies before model handoff.

The model receives this prepared snapshot and must not browse or search for missing
articles. This collector fetches a bounded set of current-window RSS candidates.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import html
import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

MAX_PER_SCOPE = 10
MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 30000
MIN_FULL_TEXT = 600
MIN_SUMMARY = 180
TIMEOUT = 15
SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "form", "button"}
BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "article", "main", "section", "div"}


def clean_text(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.article_depth = 0
        self.main_depth = 0
        self.paragraphs = []
        self.article_paragraphs = []
        self.title_parts = []
        self.in_title = False
        self.meta = {}
        self.jsonld_parts = []
        self.in_jsonld = False
        self.current_block = []
        self.current_is_article = False

    def handle_starttag(self, tag, attrs):
        attrs = {k.lower(): v for k, v in attrs}
        if tag in SKIP_TAGS:
            self.skip_depth += 1
            if tag == "script" and "ld+json" in (attrs.get("type") or "").lower():
                self.in_jsonld = True
            return
        if self.skip_depth:
            return
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            val = attrs.get("content")
            if key and val:
                self.meta[key] = clean_text(val)
        if tag == "article":
            self.article_depth += 1
        if tag == "main":
            self.main_depth += 1
        if tag in BLOCK_TAGS:
            self.current_block = []
            self.current_is_article = bool(self.article_depth or self.main_depth)

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            if tag == "script":
                self.in_jsonld = False
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag == "title":
            self.in_title = False
        if tag in BLOCK_TAGS and self.current_block:
            value = clean_text(" ".join(self.current_block))
            if len(value) >= 35:
                self.paragraphs.append(value)
                if self.current_is_article:
                    self.article_paragraphs.append(value)
            self.current_block = []
        if tag == "article" and self.article_depth:
            self.article_depth -= 1
        if tag == "main" and self.main_depth:
            self.main_depth -= 1

    def handle_data(self, data):
        if self.skip_depth:
            if self.in_jsonld:
                self.jsonld_parts.append(data)
            return
        if self.in_title:
            self.title_parts.append(data)
        if data.strip():
            self.current_block.append(data)


def jsonld_article_body(parts):
    if not parts:
        return ""
    try:
        obj = json.loads("".join(parts))
    except (ValueError, TypeError):
        return ""
    found = []
    def walk(value):
        if isinstance(value, dict):
            body = value.get("articleBody")
            if isinstance(body, str) and body.strip():
                found.append(clean_text(body))
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(obj)
    return max(found, key=len, default="")


def parse_article(raw: bytes):
    parser = ArticleParser()
    parser.feed(raw.decode("utf-8", errors="replace"))
    title = clean_text(" ".join(parser.title_parts)) or parser.meta.get("og:title") or parser.meta.get("twitter:title")
    paragraphs = parser.article_paragraphs if parser.article_paragraphs else parser.paragraphs
    text = clean_text(" ".join(paragraphs))
    method = "html_article_paragraphs" if parser.article_paragraphs else "html_paragraphs"
    if len(text) < MIN_FULL_TEXT:
        structured = jsonld_article_body(parser.jsonld_parts)
        if len(structured) > len(text):
            text, method = structured, "jsonld_articleBody"
    description = parser.meta.get("description") or parser.meta.get("og:description") or parser.meta.get("twitter:description")
    return {"title": title, "text": text[:MAX_TEXT], "description": description, "method": method}


def fetch_article(url: str):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("UNSAFE_OR_INVALID_URL")
    req = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; GlobalDigestResearch/1.0; +https://github.com/xwan008/a-market-data)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    })
    with urlopen(req, timeout=TIMEOUT) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("ARTICLE_TOO_LARGE")
        content_type = response.headers.get_content_type()
        final_url = response.geturl()
    if content_type not in {"text/html", "application/xhtml+xml"}:
        raise ValueError("UNSUPPORTED_CONTENT_TYPE:" + content_type)
    parsed_content = parse_article(raw)
    return {**parsed_content, "final_url": final_url, "content_type": content_type, "http_status": response.status, "bytes": len(raw)}


def error_code(exc):
    if isinstance(exc, HTTPError):
        return "HTTP_" + str(exc.code)
    if isinstance(exc, URLError):
        reason = exc.reason
        if isinstance(reason, TimeoutError):
            return "TIMEOUT"
        return "URL_ERROR:" + type(reason).__name__
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, ValueError):
        return str(exc)[:120]
    return type(exc).__name__


def enrich_one(item):
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    summary = clean_text(re.sub(r"<[^>]+>", " ", item.get("description") or item.get("summary") or ""))
    rss_body_raw = item.get("content_encoded") or ""
    rss_body = clean_text(re.sub(r"<[^>]+>", " ", rss_body_raw))
    result = {
        "article_id": hashlib.sha256(item["url"].encode()).hexdigest()[:16],
        "url": item["url"],
        "source_id": item.get("source_id"),
        "discovery_scope": item.get("discovery_scope"),
        "fetched_at": started,
        "status": "UNAVAILABLE",
        "extraction_method": None,
        "title": None,
        "text": "",
        "text_chars": 0,
        "summary": summary[:2000],
        "summary_chars": len(summary),
        "http_status": None,
        "error": None,
    }
    try:
        if len(rss_body) >= MIN_FULL_TEXT:
            page = {"title": item.get("title"), "text": rss_body[:MAX_TEXT],
                    "description": summary, "method": "rss_content_encoded",
                    "final_url": item["url"], "content_type": "application/rss+xml",
                    "bytes": len(rss_body_raw.encode("utf-8"))}
        else:
            page = fetch_article(item["url"])
        text = page["text"]
        title = page["title"]
        lowered = text[:4000].lower()
        if any(marker in lowered for marker in ("verify you are human", "enable javascript", "access denied", "captcha", "subscribe to continue", "sign in to continue")):
            raise ValueError("BOT_WALL_OR_PAYWALL")
        result.update(
            title=title, final_url=page["final_url"], content_type=page["content_type"],
            http_status=page.get("http_status"), response_bytes=page["bytes"], extraction_method=page["method"],
            text=text, text_chars=len(text), page_description=page["description"],
            status="FULL_TEXT" if len(text) >= MIN_FULL_TEXT else "SUMMARY_ONLY",
        )
        if result["status"] == "SUMMARY_ONLY" and len(summary) < MIN_SUMMARY and len(page["description"] or "") >= MIN_SUMMARY:
            result["summary"] = page["description"][:2000]
            result["summary_chars"] = len(result["summary"])
        if result["status"] == "SUMMARY_ONLY":
            result["text"] = ""
            result["text_chars"] = 0
            if result["summary_chars"] < MIN_SUMMARY:
                result["status"] = "UNAVAILABLE"
                result["error"] = "INSUFFICIENT_ARTICLE_TEXT"
    except Exception as exc:
        result["error"] = error_code(exc)
        if len(summary) >= MIN_SUMMARY:
            result["status"] = "SUMMARY_ONLY"
    result["content_sha256"] = hashlib.sha256(
        (result["text"] or result["summary"]).encode("utf-8")
    ).hexdigest() if result["text"] or result["summary"] else None
    return result


def prepare(snapshot):
    if snapshot.get("schema_version") != 2 or snapshot.get("result_kind") != "global_digest":
        raise ValueError("HANDOFF_SCHEMA_IDENTITY")
    candidates = [x for x in snapshot.get("current_window_feed_candidates", [])
                  if x.get("within_window_candidate") is True and x.get("url")]
    per_scope = {}
    for item in candidates:
        per_scope.setdefault(item.get("discovery_scope", "unclassified"), []).append(item)
    selected = []
    for scope, items in sorted(per_scope.items()):
        items.sort(key=lambda x: (x.get("published_at") or "", x.get("title") or ""), reverse=True)
        selected.extend(items[:MAX_PER_SCOPE])
    # Keep each candidate once even when multiple feeds syndicate the same URL.
    unique = {}
    for item in selected:
        unique.setdefault(item["url"], item)
    selected = list(unique.values())
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        content = list(pool.map(enrich_one, selected))
    by_url = {x["url"]: x for x in content}
    output = dict(snapshot)
    output["schema_version"] = 3
    output["article_content"] = content
    output["content_collection"] = {
        "version": 1,
        "strategy": "bounded_current_window_rss_article_fetch",
        "max_per_scope": MAX_PER_SCOPE,
        "selected_count": len(selected),
        "full_text_count": sum(x["status"] == "FULL_TEXT" for x in content),
        "summary_only_count": sum(x["status"] == "SUMMARY_ONLY" for x in content),
        "unavailable_count": sum(x["status"] == "UNAVAILABLE" for x in content),
        "scope_counts": {
            scope: {
                "selected": sum(x["discovery_scope"] == scope for x in content),
                "full_text": sum(x["discovery_scope"] == scope and x["status"] == "FULL_TEXT" for x in content),
                "summary_only": sum(x["discovery_scope"] == scope and x["status"] == "SUMMARY_ONLY" for x in content),
                "unavailable": sum(x["discovery_scope"] == scope and x["status"] == "UNAVAILABLE" for x in content),
            } for scope in sorted(per_scope)
        },
    }
    output["current_window_feed_candidates"] = [
        {**{k: v for k, v in item.items() if k != "content_encoded"}, "article_id": by_url[item["url"]]["article_id"],
         "content_status": by_url[item["url"]]["status"],
         "content_sha256": by_url[item["url"]]["content_sha256"]}
        if item["url"] in by_url else item
        for item in output["current_window_feed_candidates"]
    ]
    return output


def self_test():
    html_fixture = b"""<html><head><title>Fixture title</title><meta name="description" content="A sufficiently useful fixture summary for fallback validation."></head><body><nav>ignore navigation</nav><main><article><h1>Fixture title</h1><p>""" + (b"Meaningful article paragraph with enough detail for a body extraction fixture. " * 12) + b"""</p></article></main><footer>ignore footer</footer></body></html>"""
    parsed = parse_article(html_fixture)
    assert parsed["title"] == "Fixture title"
    assert len(parsed["text"]) >= MIN_FULL_TEXT
    assert "ignore navigation" not in parsed["text"] and "ignore footer" not in parsed["text"]
    fixture = {
        "schema_version": 2, "result_kind": "global_digest",
        "current_window_feed_candidates": [
            {"url": f"https://example.test/{i}", "title": f"item {i}",
             "discovery_scope": "macro_cn", "within_window_candidate": True,
             "published_at": f"2026-12-12T{i:02d}:00:00+00:00"}
            for i in range(12)
        ],
    }
    # Exercise deterministic selection without network by patching the fetch worker.
    global enrich_one
    original = enrich_one
    try:
        enrich_one = lambda item: {"url": item["url"], "article_id": item["url"].rsplit("/", 1)[-1],
                                   "discovery_scope": item["discovery_scope"], "status": "FULL_TEXT",
                                   "text": "x" * MIN_FULL_TEXT, "text_chars": MIN_FULL_TEXT,
                                   "summary": "", "summary_chars": 0, "content_sha256": "fixture"}
        out = prepare(fixture)
        assert out["schema_version"] == 3
        assert out["content_collection"]["selected_count"] == MAX_PER_SCOPE
        assert out["content_collection"]["full_text_count"] == MAX_PER_SCOPE
    finally:
        enrich_one = original
    print("Pre-collected article content checks passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=False)
    parser.add_argument("--output", type=Path, default=Path("global_digest_content_ready.json"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.input:
        parser.error("--input required")
    prepared = prepare(json.loads(args.input.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(prepared, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    report = prepared["content_collection"]
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
