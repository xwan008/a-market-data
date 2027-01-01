"""Official calendars for core US macro releases and central bank decisions."""
from __future__ import annotations

import calendar
import datetime as dt
import re
from http.client import HTTPException
from itertools import count
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

from global_digest_news import Page
from global_digest_research_material import clean

BJ = ZoneInfo("Asia/Shanghai")
NY = "America/New_York"
BLS_MIRROR = "https://blsmon1.bls.gov"
UK = "Europe/London"
ISM_REPORTS = "https://www.ismworld.org/supply-management-news-and-reports/reports/"
ISM_NEWSROOM = "https://www.prnewswire.com/news/institute-for-supply-management/"
SOURCES = {
    "bea": ("US", NY, "https://www.bea.gov/news/schedule/full"),
    "census_retail": ("US", NY, "https://www.census.gov/retail/release_schedule.html"),
    "ism": ("US", NY, ISM_REPORTS + "rob-report-calendar/"),
    "ecb": ("EU", "Europe/Berlin", "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"),
    "boj": ("Japan", "Asia/Tokyo", "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm"),
    "boe": ("UK", UK, "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates/"),
}
BEA_NEXT = "https://www.bea.gov/news/schedule/next-year"
BEA_CURRENT = "https://www.bea.gov/news/current-releases"
BEA_SERIES = {
    "GDP": (r"(?:gdp|gross-domestic-product)-(?:advance|second|third)-estimate", "GDP"),
    "PIO": ("personal-income-and-outlays", "Personal Income and Outlays"),
}
MONTH = {n[:3].lower(): i for i, n in enumerate(calendar.month_name) if n}
ISM_SERIES = {"ISM Manufacturing PMI": "pmi", "ISM Services PMI": "services"}
CALENDAR_PREFIXES = ("intl_", "bls_", "nbs_annual_", "customs_annual_", "fed_meeting_")


def local_dates(as_of, zone):
    """Convert both ends of the same 168-hour window, even over DST."""
    start = as_of.astimezone(BJ)
    end = start + dt.timedelta(days=7)
    return start.astimezone(ZoneInfo(zone)).date(), end.astimezone(ZoneInfo(zone)).date()


def calendar_error(exc):
    """Do not publish response text, URL parameters, or arbitrary parser messages."""
    if isinstance(exc, HTTPError):
        return f"HTTP_{exc.code}"
    if isinstance(exc, URLError):
        return "URL_ERROR:" + type(exc.reason).__name__
    if isinstance(exc, ValueError):
        code = str(exc).partition(":")[0]
        if re.fullmatch(r"(?:BLS|BEA|NBS|CUSTOMS|FED|ISM|BOJ|CALENDAR|WRONG|INVALID|UNRECOGNIZED|EXPECTED|RESPONSE)_[A-Z0-9_]{1,55}", code):
            return code
    return type(exc).__name__


def flat(html):
    return " ".join(clean(html).split())


def table(html):
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", html, re.I | re.S):
        cells = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]\s*>", tr, re.I | re.S)
        if cells:
            yield [flat(x) for x in cells]


def date(text, fmt):
    return dt.datetime.strptime(text, fmt).date()


def event(key, title, day, clock=None, *, end=None, zone=None):
    region, default_zone, url = SOURCES[key]
    zone = zone or default_zone
    row = dict(title=title.strip(), source_url=url, region=region, schedule_kind="official_calendar")
    if not row["title"] or (end and end < day):
        raise ValueError("INVALID_CALENDAR_EVENT")
    if clock is not None:
        local = dt.datetime.combine(day, clock, tzinfo=ZoneInfo(zone))
        row["beijing_at"] = local.astimezone(BJ).isoformat()
    else:
        row.update(local_start_date=day.isoformat(), local_end_date=(end or day).isoformat(),
                   timezone=zone, time_precision="local_date_range")
    return row


# Match the published series, not a keyword anywhere in an unrelated release.
BLS_CORE = re.compile(
    r"^(?:The )?(?:(?P<jobs>Employment Situation)|(?P<cpi>Consumer Price Index|CPI)|"
    r"(?P<ppi>Producer Price Index|PPI)|(?P<jolts>Job Openings and Labor Turnover Survey|JOLTS))\b", re.I)
BEA_CORE = re.compile(
    r"^(?:(?P<GDP>(?:U\.S\. )?(?:Gross Domestic Product|GDP)(?!\s+by\b|\s+and Personal Income by\b))"
    r"|(?P<PIO>Personal Income and Outlays)|PCE Price Index)\b", re.I)
NBS_CORE = ("国民经济运行情况", "采购经理指数", "居民消费价格指数", "工业生产者价格指数",
            "规模以上工业生产", "固定资产投资", "社会消费品零售总额", "工业经济效益", "规模以上工业企业利润")


def bea_releases(html, expected_year, url):
    release = None
    for cells in table(html):
        header = re.fullmatch(r"Year\s*:?\s*(20\d\d)", cells[0], re.I)
        if header:
            if int(header[1]) != expected_year:
                raise ValueError("WRONG_BEA_YEAR")
            # A trailing action cell may contain "View" or be empty.
            release = next((i for i, cell in enumerate(cells) if cell.casefold() == "release"), None)
            if release is None:
                raise ValueError("BEA_RELEASE_COLUMN")
            continue
        when = re.match(r"([A-Za-z]+ \d{1,2})(?:,? (20\d\d))?\s+(\d+:\d\d\s*[AP]M)", cells[0], re.I)
        if not when:
            continue
        if release is None or release >= len(cells) or cells[release].casefold() == "view":
            raise ValueError("BEA_RELEASE_COLUMN")
        if not cells[release]:
            raise ValueError("BEA_RELEASE_COLUMN")
        if not BEA_CORE.match(cells[release]):
            continue
        if when[2] and int(when[2]) != expected_year:
            raise ValueError("WRONG_BEA_YEAR")
        day = date(f"{when[1]} {expected_year}", "%B %d %Y")
        clock = dt.datetime.strptime(when[3].replace(" ", ""), "%I:%M%p").time()
        yield {**event("bea", cells[release], day, clock), "source_url": url}


def bea_notice(get, links, series):
    """Use the latest national release only. Its URL year is not the next release year."""
    slug, title = BEA_SERIES[series]
    path = re.compile(rf"(?:https://(?:www\.)?bea\.gov)?(/news/20\d\d/{slug}(?:-[a-z0-9-]+)?)/?")
    paths = {m[1] for link in links if (m := path.fullmatch(link))}
    if len(paths) != 1:
        return None
    url = "https://www.bea.gov" + paths.pop()
    text = flat(get(url)[0].decode("utf-8-sig", errors="replace"))
    parts = re.split(r"\bNext release\s*:\s*", text, flags=re.I)
    if len(parts) != 2:
        return None
    match = re.match(
        r"([A-Za-z]+ \d{1,2}, 20\d\d),? at (\d{1,2}:\d\d)\s*([ap])\.?m\.? "
        r"(E[SD]?T)\b\s*(.*)", parts[1], re.I)
    if not match:
        return None
    day, clock, half, zone, description = match.groups()
    identity = BEA_CORE.match(description)
    if not identity or identity.lastgroup != series:
        return None
    when = dt.datetime.strptime(f"{day} {clock} {half}M", "%B %d, %Y %I:%M %p").replace(tzinfo=ZoneInfo(NY))
    if zone.upper() not in ("ET", when.tzname()):
        return None
    return when, {**event("bea", title, when.date(), when.time()), "source_url": url}


def bea_year_fallback(get, first, year):
    """Keep the evidence for each series until the final cutoff is known."""
    failed = {"parse_error": "WRONG_BEA_YEAR"}
    try:
        links = Page(get(BEA_CURRENT)[0]).links
    except (OSError, HTTPException, ValueError):
        return failed
    events, next_at = [], {}
    for series in BEA_SERIES:
        try:
            notice = bea_notice(get, links, series)
        except (OSError, HTTPException, ValueError):
            continue
        if not notice:
            continue
        when, item = notice
        if when.year == year:
            events.append(item)
        elif not (first.year == year and first.month == 12 and when.year == year + 1 and when.month == 1):
            continue
        # A January notice can rule out a remaining December release, but
        # only the January job may contribute that event to the schedule.
        next_at[series] = item["beijing_at"]
    return {"events": events, "bea_next_at": next_at} if next_at else failed


def bea_coverage_error(next_at, cutoff):
    """An expired 'next release' can no longer establish future coverage."""
    missing = [key for key in BEA_SERIES
               if key not in next_at or dt.datetime.fromisoformat(next_at[key]) <= cutoff]
    if len(missing) == len(BEA_SERIES):
        raise ValueError("WRONG_BEA_YEAR")
    return f"WRONG_BEA_YEAR_{missing[0]}_UNCONFIRMED" if missing else None


def retail_releases(html):
    html = re.split(r"Advance Monthly Retail Trade Report", html, flags=re.I)[-1].split("</table>")[0]
    for cells in table(html):
        if (len(cells) >= 2 and re.fullmatch(r"[A-Za-z]+ 20\d\d", cells[0])
                and re.fullmatch(r"[A-Za-z]+ \d+, 20\d\d", cells[1])):
            yield event("census_retail", f"Advance retail sales — {cells[0]}",
                        date(cells[1], "%B %d, %Y"), dt.time(8, 30))


def annual_tables(html):
    # Link each table to its own caption or preceding heading, never the host's current year.
    year = None
    for match in re.finditer(r"<(h[1-6]|table)\b[^>]*>(.*?)</\1\s*>", html, re.I | re.S):
        tag, block = match.groups()
        if tag.lower() != "table":
            found = re.search(r"\b(20\d\d)\b", flat(block))
            if found:
                year = int(found[1])
            continue
        caption = re.search(r"<caption\b[^>]*>(.*?)</caption\s*>", block, re.I | re.S)
        found = re.search(r"\b(20\d\d)\b", flat(caption[1])) if caption else None
        if found or year:
            yield int(found[1]) if found else year, block


def ism_releases(html, conflicts=None):
    releases = {}
    for year, block in annual_tables(html):
        columns = False
        for cells in table(block):
            if cells[0].lower() == "month":
                columns = (len(cells) == 3 and "manufacturing" in cells[1].lower()
                           and "services" in cells[2].lower())
                continue
            # An empty cell preserves column identity. A missing cell does not.
            if not columns or len(cells) != 3:
                continue
            label = cells[0].removesuffix(f" {year}")
            if label not in calendar.month_name[1:]:
                continue
            month = MONTH[label[:3].lower()]
            # Keep the other series if one date is missing or invalid.
            for title, cell in zip(ISM_SERIES, cells[1:3]):
                # Older tables use e.g. "December 2026 | 1 | 3". New ones
                # include weekdays and holiday footnotes in the date cells.
                match = re.fullmatch(r"(?:(\w+day),?\s+([A-Za-z]+)\.?\s+)?(\d{1,2})\s*\**", cell, re.I)
                if not match or (match[2] and MONTH.get(match[2][:3].lower()) != month):
                    continue
                if not 1 <= int(match[3]) <= calendar.monthrange(year, month)[1]:
                    continue
                day = dt.date(year, month, int(match[3]))
                if match[1] and day.strftime("%A").lower() != match[1].lower():
                    continue
                slot = year, month, title
                if releases.setdefault(slot, day) != day:
                    releases[slot] = None  # Conflicting dates need official review.
    for (year, month, title), day in releases.items():
        if day:
            yield event("ism", title, day, dt.time(10))
        elif conflicts is not None:
            conflicts.add((dt.date(year, month, 1), title))


def boj_meetings(html):
    for year, block in annual_tables(html):
        if "Date of MPM" not in flat(block):
            continue
        for cells in table(block):
            # Only the first column is an MPM. The others list reports and minutes.
            match = re.match(r"([A-Za-z]+)\.?\s+(\d{1,2})\s*\([^)]*\),\s*"
                             r"(?:([A-Za-z]+)\.?\s+)?(\d{1,2})\s*\(", cells[0])
            if not match:
                continue
            m1 = MONTH[match[1][:3].lower()]
            m2 = MONTH[match[3][:3].lower()] if match[3] else m1
            start = dt.date(year, m1, int(match[2]))
            end = dt.date(year + (m2 < m1), m2, int(match[4]))
            yield event("boj", "Bank of Japan monetary policy meeting", start, end=end)


def ecb_meetings(html):
    start = None
    for label, what in re.findall(r"(\d\d/\d\d/20\d\d)\s+(.+?)(?=\d\d/\d\d/20\d\d|$)", flat(html)):
        if not re.search(r"(?<!non-)\bmonetary policy meeting\b", what, re.I):
            continue
        day = date(label, "%d/%m/%Y")
        if start and day == start + dt.timedelta(days=1):
            yield event("ecb", "ECB monetary policy meeting", start, end=day)
            start = None
        else:
            if start:
                yield event("ecb", "ECB monetary policy meeting", start)
            start = day
    if start:
        yield event("ecb", "ECB monetary policy meeting", start)


def boe_meetings(html):
    for year, block in re.findall(r"(20\d\d) confirmed dates(.*?)(?=20\d\d (?:confirmed|provisional) dates|$)", flat(html), re.I):
        for day in re.findall(r"\b\w+day\s+(\d{1,2} [A-Za-z]+)\s+(?=\w+ MPC)", block, re.I):
            yield event("boe", "Bank of England MPC decision", date(f"{day} {year}", "%d %B %Y"))


def ical_events(raw, *, include_cancelled=False):
    # Yield only closed events. A valid prefix must not mask a broken tail.
    text = re.sub(r"\r?\n[ \t]", "", raw).strip()
    if not text.startswith("BEGIN:VCALENDAR"):
        raise ValueError("BLS_ICAL_FORMAT")
    fields = None
    for line in text.splitlines():
        if line == "BEGIN:VEVENT":
            if fields is not None:
                raise ValueError("BLS_ICAL_INCOMPLETE")
            fields = {}
        elif line == "END:VEVENT":
            if fields is None:
                raise ValueError("BLS_ICAL_INCOMPLETE")
            if include_cancelled or fields.get("STATUS", ("", ""))[1].strip().upper() != "CANCELLED":
                yield fields
            fields = None
        elif fields is not None:
            head, sep, value = line.partition(":")
            if sep:
                fields[head.split(";")[0]] = (head, value)
    if fields is not None or not text.endswith("END:VCALENDAR"):
        raise ValueError("BLS_ICAL_INCOMPLETE")


PARSERS = {"census_retail": retail_releases, "ism": ism_releases, "boj": boj_meetings,
           "ecb": ecb_meetings, "boe": boe_meetings}


def parse(key, raw, today, *, bea_year=None, url=None):
    html = raw.decode("utf-8-sig", errors="replace")
    events = (bea_releases(html, bea_year or today.year, url or SOURCES[key][2])
              if key == "bea" else PARSERS[key](html))
    rows = list(events)
    if not rows:
        raise ValueError("UNRECOGNIZED_CALENDAR")
    return rows


def last_day(row, zone):
    if row.get("beijing_at"):
        return dt.datetime.fromisoformat(row["beijing_at"]).astimezone(ZoneInfo(zone)).date()
    return dt.date.fromisoformat(row["local_end_date"])


def ism_issue(month):
    # The October report previews November data, released in December.
    data_month = month - dt.timedelta(days=1)
    return data_month.replace(day=1) - dt.timedelta(days=1)


def ism_gaps(first, last, events):
    """Check both PMI releases per New York month before filtering the seven days."""
    listed = {(last_day(row, NY).replace(day=1), row["title"]) for row in events}
    for month in sorted({first.replace(day=1), last.replace(day=1)}):
        for title, path in ISM_SERIES.items():
            if (month, title) in listed:
                continue
            url = f"{ISM_REPORTS}ism-pmi-reports/{path}/{ism_issue(month):%B}/".lower()
            yield month, title, url


def ism_newsroom_url(index, month, title):
    # Only the issuer's own release for this exact series and issue. The
    # index provides an identifier, never a publication date or a host.
    sector = title.split()[1].lower()
    slug = f"{ism_issue(month):%B-%Y}-ism-{sector}-pmi-report".lower()
    paths = set(re.findall(
        rf'''\bhref=["'](?:https://www\.prnewswire\.com)?(/news-releases/{sector}-pmi-at-[\d-]+-{slug}-\d+\.html)["']''',
        index))
    if len(paths) != 1:
        raise ValueError("ISM_ISSUE_MISSING_OR_CONFLICT")
    return "https://www.prnewswire.com" + paths.pop()


def ism_notice(raw, month, title, url):
    # Monthly URLs have no year. Require the named series, reference period
    # and full release date in one next-release notice, never the issue date.
    text = " ".join(flat(raw.decode("utf-8-sig", errors="replace")).replace("®", "").split())
    if url.startswith("https://www.prnewswire.com/") and "SOURCE Institute for Supply Management" not in text:
        raise ValueError("ISM_WRONG_ISSUER")
    period = month - dt.timedelta(days=1)
    sector = title.split()[1]
    pattern = (rf"\bThe next (?:ISM {sector}|{sector} ISM) PMI Report featuring {period:%B %Y} data "
               rf"will be released at 10:00 a\.m\. ET on (\w+day), {month:%B} (\d{{1,2}}), {month:%Y}\b")
    days = set()
    for weekday, number in re.findall(pattern, text, re.I):
        day = month.replace(day=int(number))
        if day.strftime("%A").lower() != weekday.lower():
            raise ValueError("ISM_WEEKDAY_MISMATCH")
        days.add(day)
    if not days:
        return None
    if len(days) > 1:
        raise ValueError("ISM_NOTICE_CONFLICT")
    return {**event("ism", title, days.pop(), dt.time(10)), "source_url": url}


def ism_monthly_events(get, gaps, conflicts):
    unavailable = []
    for month, title, report in gaps:
        try:
            notice = ism_notice(get(report)[0], month, title, report)
        except (OSError, HTTPException):
            notice = None
        except ValueError as exc:
            # A contradictory notice needs review, even if a copy is available.
            if str(exc) in ("ISM_NOTICE_CONFLICT", "ISM_WEEKDAY_MISMATCH"):
                conflicts.add((month, title))
            continue
        if notice:
            yield notice
        else:
            unavailable.append((month, title))
    if not unavailable:
        return

    # Same monthly reports published by ISM through its newswire. Fetch
    # the issuer index at most once, even if both months are unavailable.
    try:
        index = get(ISM_NEWSROOM)[0].decode("utf-8", errors="replace")
    except (OSError, HTTPException, ValueError):
        return
    for month, title in unavailable:
        try:
            report = ism_newsroom_url(index, month, title)
            notice = ism_notice(get(report)[0], month, title, report)
        except (OSError, HTTPException, ValueError) as exc:
            if str(exc) in ("ISM_NOTICE_CONFLICT", "ISM_WEEKDAY_MISMATCH"):
                conflicts.add((month, title))
            continue
        if notice:
            yield notice


def collect_ism(get, first, last, retry):
    url = SOURCES["ism"][2]
    conflicts = set()
    try:
        raw, _ = get(url.rstrip("/") if retry else url)
        events = list(ism_releases(raw.decode("utf-8-sig", errors="replace"), conflicts))
        if not events and not conflicts:
            raise ValueError("UNRECOGNIZED_CALENDAR")
    except (OSError, HTTPException, ValueError):
        if not retry:
            raise
        events = list(ism_monthly_events(get, ism_gaps(first, last, []), conflicts))
        if not events and not conflicts:
            raise
    else:
        events.extend(ism_monthly_events(get, ism_gaps(first, last, events), conflicts))
    result = {"events": events}
    gaps = {(month, title) for month, title, _ in ism_gaps(first, last, events)}
    # An unambiguous issuer notice can resolve a disagreement in the annual table.
    if gaps & conflicts:
        result["blocked_slots"] = sorted(f"{m:%Y-%m}/{title}" for m, title in gaps & conflicts)
    missing = {month.strftime("%Y_%m") for month, _ in gaps}
    if missing:
        result["coverage_error"] = "ISM_INCOMPLETE_" + "_".join(sorted(missing))
    return result


def collect_page(key, url, get, first, last, year, *, retry=False):
    if key == "ism":
        return collect_ism(get, first, last, retry)
    raw, _ = get(url)
    try:
        events = parse(key, raw, first, bea_year=year, url=url)
    except (ValueError, KeyError, OverflowError) as exc:
        if key == "bea" and retry and str(exc) == "WRONG_BEA_YEAR":
            return bea_year_fallback(get, first, year)
        return {"parse_error": calendar_error(exc)}
    result = {"events": events}
    if key != "bea":
        zone = SOURCES[key][1]
        horizon = max(last_day(row, zone) for row in events)
        if horizon < first:
            result["coverage_error"] = "CALENDAR_OUTDATED"
        elif horizon.year < last.year:
            result["coverage_error"] = "CALENDAR_NEXT_YEAR_NOT_LISTED"
        elif horizon < last and horizon.month != last.month:
            result["coverage_error"] = "CALENDAR_NEXT_MONTH_NOT_LISTED"
    return result


def jobs(today, get, *, as_of=None):
    for key, (_, zone, url) in SOURCES.items():
        first, last = (local_dates(as_of, zone) if as_of
                       else (today, today + dt.timedelta(days=7)))
        years = range(first.year, last.year + 1) if key == "bea" else (first.year,)
        for year in years:
            name = "intl_" + key
            page = url
            if year != first.year:
                name += f"_{year}"
                page = BEA_NEXT

            def collect(key=key, page=page, first=first, last=last, year=year, attempts=count()):
                return collect_page(key, page, get, first, last, year, retry=next(attempts) > 0)
            yield name, collect, page
