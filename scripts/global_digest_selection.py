"""Select distinct stories before applying per-source research budgets."""
from __future__ import annotations

from collections import Counter, defaultdict, namedtuple
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit

from global_digest_research_material import normalized

LIMITS = {"ithome_rss": 35, "cns_finance_rss": 15, "wallstreetcn_rss": 10,
          "ifeng_news": 10, "zaobao_realtime": 20}

# Each signal fires at most once. Prefer concrete changes over product promotions.
IMPACT = re.compile(r"政策|法规|条例|监管|关税|出口管制|利率|降息|加息|财政|税收|医保|就业|通胀|反垄断|制裁|停火|冲突|召回|预警|安全标准|漏洞|产能|供应链|数据安全|反制|泄露|限购|限售|供应中断|罢工|撤离|民生")
CHANGE = re.compile(r"生效|实施|施行|印发|修订|取消|禁止|限额|开放|下调|上调|收紧|放宽|签署|投产|量产|通线|成功点亮|探明|落成|下线|开通|通车|投运|突破|首次|首条|首批|首单|同比|环比|增长|下降|暴涨|下跌|上涨|翻倍|扩大|削减|暂停|新高|新低")
EVIDENCE = re.compile(r"公告|通报|统计局|央行|美联储|国务院|财政部|商务部|工信部|国家[一-龥]{2,6}局|发改委|研究院|调查显示|调查称|报告显示|财报|交易所|部长会议|官方发布")
QUANTITY = re.compile(r"\d+(?:\.\d+)?\s*(?:[%％]|万亿|亿|万吨|万人|万辆|万户|万家|座|倍|千瓦|千伏|基点|个百分点)")
PROMOTION = re.compile(r"送礼首选|限时优惠|优惠券|促销|直降|到手价|券后|限时抢|预售开启|低至|元起|领券|开箱|抽奖|上架|新配色|开售|发售|票房|明星八卦")
SPECULATIVE = re.compile(r"传闻|网传|规格曝光|消息称|爆料|疑似|据传|网友猜测|有望|或将")


def information_value(row):
    title = row["title"]
    text = (row.get("research_material") or {}).get("text", "")
    evidence = title + " " + text[:180]
    # A concrete development may be buried in the summary. Count each
    # signal once, giving a smaller weight to summary-only matches.
    def signal(pattern):
        return 3 if pattern.search(title) else int(bool(pattern.search(text[:180])))

    score = (signal(IMPACT) + signal(CHANGE)
             + 2 * bool(EVIDENCE.search(evidence)) + bool(QUANTITY.search(evidence))
             + bool(text) - 5 * bool(PROMOTION.search(title))
             - 2 * bool(SPECULATIVE.search(title)))
    # Ties must not depend on publisher ordering or publication time.
    return (-score, -min(len(text), 180), normalized(title), row["url"])


Fingerprint = namedtuple("Fingerprint", "url title grams numbers directions abstract_grams abstract_numbers")
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?%?")
DIRECTION = re.compile(r"上调|下调|增加|减少|上涨|下跌|增长|下降|收紧|放宽|否认|取消|暂停|恢复|未能|不再")


def fingerprint(row):
    url = urlsplit(row["url"])
    query = sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in {"spm", "fbclid"})
    key = (url.netloc.lower(), url.path.rstrip("/"), urlencode(query))
    title = unicodedata.normalize("NFKC", row["title"]).casefold()
    words = normalized(title)
    grams = set(zip(words, words[1:]))
    text = unicodedata.normalize("NFKC", (row.get("research_material") or {}).get("text", ""))[:180]
    abstract = normalized(text)
    return Fingerprint(key, words, grams, NUMBER.findall(title), DIRECTION.findall(title),
                       set(zip(abstract, abstract[1:], abstract[2:])), set(NUMBER.findall(text)))


def same_story(a, b):
    if a.url == b.url:
        return True
    if a.directions != b.directions or (a.numbers and b.numbers and a.numbers != b.numbers):
        return False  # keep changed numbers or direction, even when punctuation was normalized
    if a.title and a.title == b.title and a.numbers == b.numbers:
        return True
    # Conservative near-match: prevent unrelated short or boilerplate items merging.
    if min(len(a.title), len(b.title)) < 10:
        return False
    common = len(a.grams & b.grams)
    shorter, longer = sorted((len(a.grams), len(b.grams)))
    if shorter < 8:
        return False
    if a.numbers == b.numbers and common >= shorter * .92 and common >= longer * .70:
        return True
    # A figure may appear in one headline and the other article's summary.
    # Require substantial supporting text as well as similar headlines.
    if common < shorter * .65:
        return False
    if a.numbers != b.numbers and not (set(a.numbers) <= b.abstract_numbers
                                       and set(b.numbers) <= a.abstract_numbers):
        return False
    shared = len(a.abstract_grams & b.abstract_grams)
    return shared >= max(25, .6 * min(len(a.abstract_grams), len(b.abstract_grams)))


def select_news(rows):
    """Keep other channels intact. Match copies against retained articles first."""
    keep = set()
    groups = []
    existing = []
    counts = Counter()
    for i, row in enumerate(rows):
        if row.get("source_id") not in LIMITS:
            keep.add(i)
            if (row.get("research_material") or {}).get("text") and row.get("url"):
                existing.append((fingerprint(row), [i]))
    # A feed may arrive newest first. Its order must not decide near-match groups.
    pending = sorted((i for i in range(len(rows)) if i not in keep),
                     key=lambda i: (normalized(rows[i]["title"]), rows[i]["url"]))
    for i in pending:
        row = rows[i]
        counts[row["source_id"]] += 1
        key = fingerprint(row)
        for other, members in existing + groups:
            if same_story(key, other):
                members.append(i)
                break
        else:
            groups.append((key, [i]))

    # Resolve one representative per group, then rank the unique candidates.
    pool = defaultdict(list)
    copies = {}
    for _, members in existing + groups:
        first = members[0]
        winner = first
        if first not in keep:
            winner = min(members, key=lambda k: information_value(rows[k]))
            pool[rows[winner]["source_id"]].append(winner)
        if len(members) > 1:
            copies[winner] = [{"source_id": rows[i]["source_id"], "url": rows[i]["url"],
                               "published_at": rows[i]["published_at"]}
                              for i in members if i != winner]

    stats = {}
    for name, limit in LIMITS.items():
        ranked = sorted(pool[name], key=lambda k: information_value(rows[k]))
        chosen = ranked[:limit]
        keep.update(chosen)
        stats[name] = {"limit": limit, "eligible": counts[name],
                       "duplicates": counts[name] - len(ranked),
                       "excluded_by_limit": len(ranked) - len(chosen), "retained": len(chosen)}
    # Assign F references later, after selection. Never attach a discarded copy's
    # excerpt to the representative's URL or give it a second research slot.
    return [dict(rows[i], also_reported=copies[i]) if i in copies else rows[i]
            for i in sorted(keep)], stats
