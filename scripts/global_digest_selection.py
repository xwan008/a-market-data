"""Select distinct stories before applying per-source research budgets."""
from __future__ import annotations

from collections import Counter, namedtuple
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit

from global_digest_research_material import normalized

LIMITS = {"huxiu_rss": 20, "ithome_rss": 35, "cns_finance_rss": 15, "wallstreetcn_rss": 10,
          "ifeng_news": 10, "zaobao_realtime": 20}

# Each signal fires at most once. Prefer concrete changes over product promotions.
IMPACT = re.compile(r"政策|法规|条例|监管|关税|出口管制|利率|降息|加息|财政|税收|医保|就业|通胀|反垄断|制裁|停火|冲突|召回|预警|安全标准|漏洞|产能|供应链|数据安全|反制|泄露|限购|限售|供应中断|罢工|撤离|民生")
CHANGE = re.compile(r"生效|实施|施行|印发|修订|取消|禁止|限额|开放|下调|上调|收紧|放宽|签署|投产|量产|通线|成功点亮|探明|落成|下线|开通|通车|投运|突破|首次|首条|首批|首单|同比|环比|增长|下降|暴涨|下跌|上涨|翻倍|扩大|削减|暂停|新高|新低")
EVIDENCE = re.compile(r"公告|通报|统计局|央行|美联储|国务院|财政部|商务部|工信部|国家[一-龥]{2,6}局|发改委|研究院|调查显示|调查称|报告显示|财报|交易所|部长会议|官方发布")
RISK = re.compile(r"投毒|假冒|恶意软件|漏洞|网络攻击|泄露|冒用|召回|预警|灾害|地震|停航|停运|受伤|死亡")
DEAL = re.compile(r"\d\s*(?:→|降至)\s*\d+\s*元|优惠券|限时优惠|促销|直降|到手价|券后|限时抢|低至\s*\d+元|领券|京东自营|国补.{0,6}\d+%")
PRODUCT = re.compile(r"预售开启|元起|开箱|抽奖|新配色|开售|发售|规格曝光")
SPECULATIVE = re.compile(r"传闻|网传|消息称|爆料|疑似|据传|网友猜测|有望|或将")
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?%?")
MEASURE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*(个百分点|基点|%|万亿元|亿元|万亿|亿|万吨|万人|万辆|万户|万家|万元|公里|米|千瓦|千伏|倍|吨|人|个|家|座|台|件|月|年)")
NEGATIVE = re.compile(r"未(?:获|能|经|被)?批准|未获批|不批准|不予|尚未|并未|否认|辟谣|未能|不再|取消|撤销|暂停|未通过")
UP = re.compile(r"上调|增加|上涨|增长|提高|回升|上升|放宽|恢复")
DOWN = re.compile(r"下调|减少|下跌|下降|降低|回落|收紧|封闭")


def grams(text):
    return set(zip(text, text[1:]))


def information_value(row):
    title = unicodedata.normalize("NFKC", row["title"])
    text = (row.get("research_material") or {}).get("text", "")
    evidence = title + " " + text
    risk = bool(RISK.search(title))

    def signal(pattern):
        return 3 if pattern.search(title) else int(bool(pattern.search(text)))

    # Dates, model numbers and repeated figures are not independent evidence.
    facts = {(n, unit) for n, unit in MEASURE.findall(evidence) if unit not in {"年", "月"}}
    score = (signal(IMPACT) + signal(CHANGE) + 3 * risk
             + 2 * bool(EVIDENCE.search(evidence)) + min(len(facts), 2) + bool(text)
             - 8 * bool(DEAL.search(title) and not risk)
             - 2 * bool(PRODUCT.search(title) and not risk)
             - 2 * bool(SPECULATIVE.search(title)))
    # Prefer additional detail over headline repetition or padded descriptions.
    words = normalized(title)
    detail = len(grams(normalized(text)) - grams(words))
    return (-score, -detail, words, row["url"], row["source_id"])


Fingerprint = namedtuple("Fingerprint", "url title grams numbers labels negative direction facts abstract")


def fingerprint(row):
    url = urlsplit(row["url"])
    query = sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in {"spm", "fbclid"})
    key = (url.netloc.lower(), url.path.rstrip("/"), urlencode(query))
    title = unicodedata.normalize("NFKC", row["title"]).casefold()
    text = unicodedata.normalize("NFKC", (row.get("research_material") or {}).get("text", ""))
    words, abstract = normalized(title), normalized(text)
    facts = {}
    for value, unit in MEASURE.findall(title + " " + text):
        facts.setdefault(unit, set()).add(value)
    direction = (bool(UP.search(title)), bool(DOWN.search(title)))
    if not any(direction):
        direction = (bool(UP.search(text)), bool(DOWN.search(text)))
    return Fingerprint(key, words, grams(words), set(NUMBER.findall(title)),
                       set(re.findall(r"[a-z]{3,}(?=\s*\d)", title)),
                       bool(NEGATIVE.search(title) or NEGATIVE.search(text)), direction, facts,
                       set(zip(abstract, abstract[1:], abstract[2:])))


def conflict(a, b):
    if a.negative != b.negative or (any(a.direction) and any(b.direction) and a.direction != b.direction):
        return True
    if a.labels and b.labels and a.labels.isdisjoint(b.labels):
        return True
    # Extra detail is fine, but one shared figure cannot hide a revised one.
    for unit in a.facts.keys() & b.facts.keys():
        left, right = a.facts[unit], b.facts[unit]
        if left - right and right - left:
            return True
    for number in a.numbers & b.numbers:
        left = {u for u, values in a.facts.items() if number in values}
        right = {u for u, values in b.facts.items() if number in values}
        if left and right and left.isdisjoint(right):
            return True
    return False


def same_story(a, b):
    if conflict(a, b):
        return False
    same_numbers = a.numbers == b.numbers
    if same_numbers and (a.url == b.url or (a.title and a.title == b.title)):
        return True
    shorter, longer = sorted((len(a.grams), len(b.grams)))
    if shorter < 6:
        return False
    common = len(a.grams & b.grams)
    if same_numbers and common >= max(8, shorter * .92, longer * .70):
        return True
    # For paraphrases require both shared subject wording and supporting text.
    if common < max(3, shorter * .35) or (common < shorter * .65 and not a.numbers & b.numbers):
        return False
    shared = len(a.abstract & b.abstract)
    if shared < max(22, .5 * min(len(a.abstract), len(b.abstract))):
        return False
    if not same_numbers:
        # Do not bridge unrelated versions with different headline figures.
        for left, right in ((a, b), (b, a)):
            for n in left.numbers - right.numbers:
                if not any(n.rstrip("%") in values for values in right.facts.values()) and n not in left.facts.get("年", ()):
                    return False
    return True


def select_news(rows):
    """Group first, then let each source compete for unfilled story slots."""
    keep = {i for i, row in enumerate(rows) if row.get("source_id") not in LIMITS}
    pending = sorted((i for i in range(len(rows)) if i not in keep),
                     key=lambda i: (normalized(rows[i]["title"]), rows[i]["url"], rows[i]["source_id"]))
    keys = {i: fingerprint(r) for i, r in enumerate(rows)
            if i not in keep or (r.get("url") and (r.get("research_material") or {}).get("text"))}
    groups = [[i] for i in keys if i in keep]
    membership = {}
    for i in pending:
        for group in groups:
            if same_story(keys[group[0]], keys[i]) and all(
                    not conflict(keys[j], keys[i]) for j in group[1:]):
                group.append(i)
                break
        else:
            group = [i]
            groups.append(group)
        membership[i] = group

    # A full source must not suppress a lower-ranked copy at another source.
    retained = Counter()
    winners = {group[0]: group[0] for group in groups if group[0] in keep}
    for i in sorted(pending, key=lambda j: information_value(rows[j])):
        first, name = membership[i][0], rows[i]["source_id"]
        if first not in winners and retained[name] < LIMITS[name]:
            winners[first] = i
            retained[name] += 1
            keep.add(i)

    excluded = Counter()
    copies = {}
    for group in groups:
        winner = winners.get(group[0])
        if winner is None:
            best = min(group, key=lambda j: information_value(rows[j]))
            excluded[rows[best]["source_id"]] += 1
        elif len(group) > 1:
            copies[winner] = [{k: rows[i][k] for k in ("source_id", "url", "published_at")}
                              for i in group if i != winner]
    counts = Counter(rows[i]["source_id"] for i in pending)
    stats = {name: {"limit": limit, "eligible": counts[name], "retained": retained[name],
                    "excluded_by_limit": excluded[name],
                    "duplicates": counts[name] - retained[name] - excluded[name]}
             for name, limit in LIMITS.items()}
    return [dict(rows[i], also_reported=copies[i]) if i in copies else rows[i]
            for i in sorted(keep)], stats
