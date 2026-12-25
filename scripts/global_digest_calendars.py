"""Official international calendars. Dates without a published clock stay local."""
from __future__ import annotations

import calendar
import datetime as dt
import re
from zoneinfo import ZoneInfo

from global_digest_research_material import clean

BJ = ZoneInfo("Asia/Shanghai")
NY = "America/New_York"
UK = "Europe/London"
SOURCES = {
    "bea": ("US", NY, "https://www.bea.gov/news/schedule/full"),
    "census_retail": ("US", NY, "https://www.census.gov/retail/release_schedule.html"),
    "census_m3": ("US", NY, "https://www.census.gov/manufacturing/m3/release_schedule.html"),
    "census_trade": ("US", NY, "https://www.census.gov/econ/indicators/release_schedule.html"),
    "eurostat": ("EU", "Europe/Luxembourg", "https://ec.europa.eu/eurostat/o/calendars/eventsIcal?theme=0&category=2"),
    "ecb": ("EU", "Europe/Berlin", "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"),
    "boj": ("Japan", "Asia/Tokyo", "https://www.boj.or.jp/en/about/calendar/"),
    "ons": ("UK", UK, "https://www.ons.gov.uk/releasecalendar?page=1&release-type=type-upcoming&limit=100"),
    "boe": ("UK", UK, "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates/"),
    "un": ("UN", "Europe/Zurich", "https://www.ungeneva.org/en/news-media/calendar-major-meetings"),
    "itu": ("ITU", None, "https://www.itu.int/en/events/Pages/Calendar-Events.aspx"),
}
BEA_NEXT = "https://www.bea.gov/news/schedule/next-year"
MONTH = {n[:3].lower(): i for i, n in enumerate(calendar.month_name) if n}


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
        if when[2] and int(when[2]) != expected_year:
            raise ValueError("WRONG_BEA_YEAR")
        day = date(f"{when[1]} {expected_year}", "%B %d %Y")
        clock = dt.datetime.strptime(when[3].replace(" ", ""), "%I:%M%p").time()
        yield {**event("bea", cells[release], day, clock), "source_url": url}


def us_releases(key, html):
    if key == "census_retail":
        html = re.split(r"Advance Monthly Retail Trade Report", html, flags=re.I)[-1].split("</table>")[0]
    for cells in table(html):
        if len(cells) < 2 or not re.fullmatch(r"[A-Za-z]+ 20\d\d", cells[0]):
            continue
        if key == "census_m3":
            for col, title, clock in [(1, "Advance durable goods", dt.time(8, 30)),
                                      (2, "Manufacturers' shipments, inventories and orders", dt.time(10))]:
                if col < len(cells) and re.fullmatch(r"\d+/\d+/20\d\d", cells[col]):
                    yield event(key, f"{title} — {cells[0]}", date(cells[col], "%m/%d/%Y"), clock)
        elif re.fullmatch(r"[A-Za-z]+ \d+, 20\d\d", cells[1]):
            retail = key == "census_retail"
            title = "Advance retail sales" if retail else "Advance economic indicators (trade and inventories)"
            yield event(key, f"{title} — {cells[0]}", date(cells[1], "%B %d, %Y"),
                        dt.time(8, 30) if retail else None)


def eurostat(raw):
    text = re.sub(r"\r?\n[ \t]", "", raw)
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        fields = {}
        for line in block.strip().splitlines():
            head, sep, value = line.partition(":")
            if sep:
                fields[head.split(";")[0]] = (head, value)
        if fields.get("STATUS", ("", ""))[1] == "CANCELLED":
            continue
        head, start = fields["DTSTART"]
        title = fields["SUMMARY"][1].replace(r"\,", ",").replace(r"\n", " ")
        if re.fullmatch(r"\d{8}", start):
            yield event("eurostat", title, date(start, "%Y%m%d"))
        else:
            local = dt.datetime.strptime(start.rstrip("Z"), "%Y%m%dT%H%M%S")
            tz = re.search(r'TZID="?([^";]+)', head)
            zone = "UTC" if start.endswith("Z") else tz[1] if tz else None
            yield event("eurostat", title, local.date(), local.time(), zone=zone)


def policy(key, html, today):
    text = flat(html)
    if key == "ecb":
        for day, what in re.findall(r"(\d\d/\d\d/20\d\d)\s+(.+?)(?=\d\d/\d\d/20\d\d|$)", text):
            if re.search(r"(?<!non-)monetary policy meeting", what, re.I):
                title = "ECB monetary policy meeting" + (" and press conference" if "press conference" in what else "")
                yield event(key, title, date(day, "%d/%m/%Y"))
    elif key == "boe":
        for year, block in re.findall(r"(20\d\d) confirmed dates(.*?)(?=20\d\d (?:confirmed|provisional) dates|$)", text, re.I):
            for day in re.findall(r"\b\w+day\s+(\d{1,2} [A-Za-z]+)\s+(?=\w+ MPC)", block, re.I):
                yield event(key, "Bank of England MPC decision and minutes", date(f"{day} {year}", "%d %B %Y"))
    elif key == "ons":
        for li in re.findall(r"<li\b[^>]*>(.*?)</li\s*>", html, re.S | re.I):
            match = re.search(r"(.+?)\s+Release date:\s*(\d+ \w+ 20\d\d)\s+(\d+:\d\d\s*[ap]m)\s*\|?\s*Confirmed", flat(li), re.I)
            if match and not re.search(r"\b(time ?series|dataset)\b", match[1], re.I):
                yield event(key, match[1], date(match[2], "%d %B %Y"),
                            dt.datetime.strptime(match[3].replace(" ", ""), "%I:%M%p").time())
    else:
        month = day = None
        for cells in table(html):
            if len(cells) == 2 and day:
                cells.insert(0, "")
            if len(cells) != 3:
                continue
            label, clock, title = cells
            if label:
                m = re.fullmatch(r"(?:([A-Za-z]+)\.?\s*)?(\d{1,2})(?:,? (20\d\d))?", label)
                if not m:
                    day = None
                    continue
                month = MONTH.get(m[1][:3].lower()) if m[1] else month
                if not month:
                    continue
                # BOJ's rolling release table uses month/day without a year.
                year = int(m[3]) if m[3] else today.year + (month < today.month - 6) - (month > today.month + 6)
                day = dt.date(year, month, int(m[2]))
            if day and title:
                exact = dt.time(*map(int, clock.split(":"))) if re.fullmatch(r"\d{1,2}:\d\d", clock) else None
                yield event(key, title, day, exact)


def geneva_date(label, year):
    # The annual table mixes "26-June", "28 Sept." and "9 November".
    parsed = re.fullmatch(r"(\d{1,2})-?([A-Za-z]{3,})\.*", label.replace(" ", ""))
    if not parsed:
        raise ValueError("UN_DATE")
    return dt.date(year, MONTH[parsed[2][:3].lower()], int(parsed[1]))


def conferences(key, html, today):
    if key == "un":
        year = re.search(r"HELD AT UNOG IN (20\d\d)", flat(html), re.I)
        if not year or int(year[1]) != today.year:
            raise ValueError("WRONG_UN_CALENDAR_YEAR")
    for cells in table(html):
        if key == "itu":
            for i, value in enumerate(cells):
                if re.fullmatch(r"20\d\d-\d\d-\d\d", value) and len(cells) >= i + 7:
                    start, end, sector, group, title, place, state = cells[i:i+7]
                    if state.lower() == "confirmed":
                        yield event(key, " / ".join(x for x in (sector, group, title) if x),
                                    dt.date.fromisoformat(start), end=dt.date.fromisoformat(end))
                    break
        elif len(cells) >= 2 and re.match(r"\d", cells[1]):
            start = geneva_date(cells[1], today.year)
            end = geneva_date(cells[2], today.year) if len(cells) > 2 and cells[2] else start
            yield event(key, cells[0], start, end=end)


def parse(key, raw, today, *, bea_year=None, url=None):
    html = raw.decode("utf-8-sig", errors="replace")
    if key == "bea":
        events = bea_releases(html, bea_year or today.year, url or SOURCES[key][2])
    elif key == "eurostat":
        events = eurostat(html)
    elif key in ("ecb", "boe", "boj", "ons"):
        events = policy(key, html, today)
    elif key in ("un", "itu"):
        events = conferences(key, html, today)
    else:
        events = us_releases(key, html)
    rows = list(events)
    if not rows:
        raise ValueError("UNRECOGNIZED_CALENDAR")
    if key == "itu":
        rows = [r for r in rows if "rapporteur group meeting" not in r["title"].lower()]
    return rows


def jobs(today, get, *, as_of=None):
    # BEA switches its relative URLs on US time. Keep each page independent.
    year = as_of.astimezone(ZoneInfo(NY)).year if as_of else today.year
    pages = [("intl_" + key, key, url, year) for key, (_, _, url) in SOURCES.items()]
    if (today + dt.timedelta(days=7)).year > year:
        pages.append((f"intl_bea_{year+1}", "bea", BEA_NEXT, year+1))
    for name, key, url, expected in pages:
        def collect(key=key, url=url, expected=expected):
            raw, _ = get(url)
            try:
                events = parse(key, raw, today, bea_year=expected, url=url)
            except (ValueError, KeyError, OverflowError) as exc:
                # Never persist page content or arbitrary exception messages.
                code = str(exc) if str(exc) in {
                    "UNRECOGNIZED_CALENDAR", "WRONG_UN_CALENDAR_YEAR",
                    "UN_DATE", "INVALID_CALENDAR_EVENT", "WRONG_BEA_YEAR", "BEA_RELEASE_COLUMN"
                } else type(exc).__name__
                return {"parse_error": code}
            return {"events": events}
        yield name, collect, url
