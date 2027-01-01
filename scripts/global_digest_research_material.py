"""Build small news research materials. These are not verified facts or summaries.

Keep only bounded descriptions and link metadata. No article bodies.
"""
from __future__ import annotations

import re
import unicodedata
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_CHARS = 300
BOUNDARY = re.compile(r"[。！？；\n]|[.!?;](?=\s|$)")
PLACEHOLDERS = {"comments", "discussion", "read more", "阅读全文", "阅读更多", "查看全文"}
FEED_METADATA_FIELDS = (
    "title", "url", "published_at", "provider_date_raw",
    "source", "source_id", "discovery_scope", "observed_at",
    "within_window_candidate", "content_verified", "also_reported",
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


def without_headline(title, text):
    """Only remove an exact, delimited lead. Keep bylines, revisions and qualifiers."""
    for separator in ("\n", " — ", " | ", "。"):
        if text.startswith(title + separator):
            return text[len(title + separator):].strip()
    # Techmeme repeats the headline after the byline, before the actual excerpt.
    byline, newline, story = text.partition("\n")
    if newline and byline.endswith(":"):
        lead, sep, rest = story.partition(" — ")
        if sep and lead and (title == lead or
                            (title.startswith(lead + " (") and title.endswith(")") and
                             normalized(title[len(lead):]) == normalized(byline))):
            return byline + "\n" + rest.strip() if rest.strip() else ""
    return text


def material(item, title):
    text = without_headline(title, clean(item.findtext("description")))
    field = "description"
    # Do not fall back to content:encoded or fetch article pages.
    if not normalized(text) or normalized(text) == normalized(clean(title)) or text.casefold() in PLACEHOLDERS:
        return {"kind": "TITLE_ONLY", "text": "", "field": None, "truncated": False}
    short, truncated = prefix(text)
    return {"kind": "RSS_EXCERPT" if truncated else "RSS_DESCRIPTION",
            "text": short, "field": field, "truncated": truncated}


def rss_title(node):
    """Accept plain text only. Inspect the whole title before applying the size cap."""
    if node is None or len(node):
        return ""
    return plain_title(node.text or "")


def plain_title(value):
    title = value.strip()
    check = title
    for _ in range(4):
        if re.search(r"<[a-zA-Z!?/]", check):
            return ""
        decoded = unescape(check)
        if decoded == check:
            return title[:400]
        check = decoded
    return ""


def related_news(item):
    """Only collect link metadata supplied by the feed; do not follow URLs."""
    result = []
    for node in item.iter():
        if node.tag.rsplit("}", 1)[-1] != "news_item":
            continue
        fields = {child.tag.rsplit("}", 1)[-1]: child for child in node}
        link = fields.get("news_item_url")
        url = (link.text or "").strip() if link is not None else ""
        title = rss_title(fields.get("news_item_title"))
        if title and urlsplit(url).scheme in {"http", "https"} and urlsplit(url).hostname:
            result.append({"title": title, "url": url})
    return result[:3]


def metadata_candidate(item):
    # Keep only the explicit metadata fields; material is attached separately.
    return {key: item[key] for key in FEED_METADATA_FIELDS if key in item}


def compact_candidate(item):
    row = metadata_candidate(item)
    m = item.get("research_material") or {}
    text = m.get("text", "")
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        raise ValueError("INVALID_RESEARCH_MATERIAL_LENGTH")
    kind = m.get("kind", "TITLE_ONLY")
    if kind not in {"RSS_EXCERPT", "RSS_DESCRIPTION", "META_DESCRIPTION", "META_EXCERPT",
                    "OFFICIAL_EXCERPT", "TITLE_ONLY"}:
        raise ValueError("INVALID_RESEARCH_MATERIAL_KIND")
    if (kind == "TITLE_ONLY") != (not text):
        raise ValueError("INCONSISTENT_RESEARCH_MATERIAL")
    row["research_material"] = {"kind": kind, "text": text,
                                "field": m.get("field"), "truncated": bool(m.get("truncated"))}
    row["related_news"] = [{k: x[k] for k in ("title", "url")}
                           for x in item.get("related_news", [])[:3]]
    return row
