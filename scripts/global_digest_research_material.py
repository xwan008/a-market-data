"""Build small RSS research materials. These are not verified facts or summaries.

Raw feed bodies are never returned by this module. Only explicitly reusable
source material may enter the existing public Git snapshot.
"""
from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_CHARS = 300
BOUNDARY = re.compile(r"[。！？；\n]|[.!?;](?=\s|$)")
PLACEHOLDERS = {"comments", "discussion", "read more", "阅读全文", "阅读更多", "查看全文"}
PUBLIC_FEED_FIELDS = (
    "title", "url", "published_at", "provider_date_raw", "discussion_url",
    "source", "source_id", "discovery_scope", "observed_at",
    "within_window_candidate", "content_verified",
)


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1
        elif not self.skip and tag in {"p", "div", "br", "li", "section"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self.skip:
            self.skip -= 1
        elif not self.skip and tag in {"p", "div", "li", "section"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def clean(value):
    parser = Text()
    parser.feed(value or "")
    parser.close()
    return "\n".join(s for line in "".join(parser.parts).splitlines()
                     if (s := " ".join(line.split())))


def normalized(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def prefix(value):
    if len(value) <= MAX_CHARS:
        return value, False
    cut = value[:MAX_CHARS]
    ends = [m.end() for m in BOUNDARY.finditer(cut)]
    if ends and ends[-1] >= MAX_CHARS * .6:
        cut = cut[:ends[-1]]
    return cut.rstrip(), True


def material(item, title):
    text = clean(item.findtext("description"))
    field = "description"
    # RSS description is often a body, not an editor-written summary.
    # Only use content:encoded if description is absent/repetitive.
    if not normalized(text) or normalized(text) == normalized(clean(title)) or text.casefold() in PLACEHOLDERS:
        text = clean(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded"))
        field = "content:encoded"
    if not normalized(text) or normalized(text) == normalized(clean(title)) or text.casefold() in PLACEHOLDERS:
        return {"kind": "TITLE_ONLY", "text": "", "field": None, "truncated": False}
    short, truncated = prefix(text)
    return {"kind": "RSS_EXCERPT" if truncated else "RSS_DESCRIPTION",
            "text": short, "field": field, "truncated": truncated}


def related_news(item):
    """Only collect link metadata supplied by the feed; do not follow URLs."""
    result = []
    for node in item.iter():
        if node.tag.rsplit("}", 1)[-1] != "news_item":
            continue
        fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in node}
        url = fields.get("news_item_url", "")
        title = fields.get("news_item_title", "")
        if title and urlsplit(url).scheme in {"http", "https"} and urlsplit(url).hostname:
            result.append({"title": title[:400], "url": url})
    return result[:3]


def public_candidate(item):
    # Explicit allowlist: never leak material or unknown raw-feed fields.
    return {key: item[key] for key in PUBLIC_FEED_FIELDS if key in item}


def compact_candidate(item):
    row = public_candidate(item)
    m = item.get("research_material") or {}
    text = m.get("text", "")
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        raise ValueError("INVALID_RESEARCH_MATERIAL_LENGTH")
    kind = m.get("kind", "TITLE_ONLY")
    if kind not in {"RSS_EXCERPT", "RSS_DESCRIPTION", "TITLE_ONLY"}:
        raise ValueError("INVALID_RESEARCH_MATERIAL_KIND")
    if (kind == "TITLE_ONLY") != (not text):
        raise ValueError("INCONSISTENT_RESEARCH_MATERIAL")
    row["research_material"] = {"kind": kind, "text": text,
                                "field": m.get("field"), "truncated": bool(m.get("truncated"))}
    row["related_news"] = [{k: x[k] for k in ("title", "url")}
                           for x in item.get("related_news", [])[:3]]
    return row


# Default deny. A source rule must have a documented reuse basis, and must
# match both source identity and the actual article origin.
PUBLIC_REUSE_RULES = {
    "fed_press_rss": {
        "host": "www.federalreserve.gov",
        "path_prefix": "/newsevents/pressreleases/",
        "source_url": "https://www.federalreserve.gov/feeds/press_all.xml",
        "policy_url": "https://www.federalreserve.gov/disclaimer.htm",
    },
}


def publishable_candidate(item):
    row = compact_candidate(item)
    rule = PUBLIC_REUSE_RULES.get(row.get("source_id"))
    url = urlsplit(row.get("url") or "")
    allowed = bool(rule and row.get("source") == rule["source_url"]
                   and url.scheme == "https" and url.netloc == rule["host"]
                   and url.path.startswith(rule["path_prefix"]))
    m = row["research_material"]
    if allowed and m["field"] == "description" and m["text"]:
        # Fed's policy excludes separately identified third-party content.
        # Only official release feed descriptions, never content:encoded.
        if re.search(r"copyright|©|all rights reserved|third.party|reprinted", m["text"], re.I):
            allowed = False
        else:
            row["material_status"] = "REUSABLE_SOURCE_DESCRIPTION"
            row["material_policy_url"] = rule["policy_url"]
            return row
    row["material_status"] = ("REUSE_NOT_CONFIRMED" if m["text"] else "TITLE_ONLY")
    row["research_material"] = {"kind":"TITLE_ONLY", "text":"", "field":None, "truncated":False}
    return row


def compact_groups(items):
    """Group exact URL+title duplicates for display, retaining each source."""
    groups = {}
    for item in items:
        row = publishable_candidate(item)
        key = (row.get("url"), row.get("title"))
        # Generic trend URLs are never identity on their own.
        group = groups.setdefault(key, {"entries": []})
        group["entries"].append(row)
    return list(groups.values())
