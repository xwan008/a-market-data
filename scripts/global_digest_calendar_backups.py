"""Independent US release calendars. Only fixed public hosts, no credentials or news bodies."""
from __future__ import annotations

import calendar
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
from http.client import HTTPException
import re
import subprocess
from zoneinfo import ZoneInfo

from global_digest_calendars import NY, ISM_SERIES, flat, local_dates, table
from global_digest_news import Page
from global_digest_research_material import clean

OMB = "https://www.whitehouse.gov/omb/information-resources/guidance/us-principal-federal-economic-indicators/"
SCOTIA = ("https://www.scotiabank.com/ca/en/about/economics/economics-publications/"
          "post.other-publications.calendar-of-economic-release-dates.calendar-of-economic-release-dates--")
FRED = "https://fred.stlouisfed.org/releases/calendar"
JOLTS_MIRRORS = {"SignalStack": "https://www.signalstack.news/economic-calendar/jolts/",
                 "EconomicData": "https://economicdata.io/releases/jolts/"}
HOSTS = {"www.whitehouse.gov", "www.scotiabank.com", "fred.stlouisfed.org",
         "www.signalstack.news", "economicdata.io"}
SOURCE_ERRORS = (OSError, HTTPException, ValueError, subprocess.SubprocessError, OverflowError)
US = {
    "bls": ("jobs", "cpi", "ppi", "jolts"),
    "intl_bea": ("GDP", "PIO"),
    "intl_census_retail": ("retail",),
    "intl_ism": tuple(ISM_SERIES),
}
TITLES = {"jobs": "Employment Situation", "cpi": "Consumer Price Index",
          "ppi": "Producer Price Index", "jolts": "Job Openings and Labor Turnover Survey",
          "GDP": "GDP", "PIO": "Personal Income and Outlays", "retail": "Advance retail sales",
          **{title: title for title in ISM_SERIES}}
OMB_LABELS = {
    "The Employment Situation": "jobs", "Consumer Price Index": "cpi", "Producer Price Indexes": "ppi",
    "Gross Domestic Product": "GDP", "Personal Income and Outlays": "PIO",
    "Advance Monthly Sales for Retail and Food Services": "retail",
}
BANK_LABELS = {
    "employment report": "jobs", "cpi": "cpi", "ppi": "ppi", "retail sales": "retail",
    "gdp": "GDP", "personal income & spending": "PIO", "ism manufacturing index": "ISM Manufacturing PMI",
    "ism non-manufacturing composite": "ISM Services PMI", "ism services index": "ISM Services PMI",
    "jolts job openings": "jolts",
}


def month_start(day):
    return day.replace(day=1)


def months(at):
    return sorted(set(map(month_start, local_dates(at, NY))))


def scotia_url(month):
    return SCOTIA + month.strftime("%B-%Y").lower() + "-.html"


def fred_url(month):
    end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    return f"{FRED}?rid=192&vs={month}&ve={end}&view=week"


def omb_url(raw, year):
    # The path changes when the next federal timetable is issued.
    pattern = rf"(?:https://www\.whitehouse\.gov)?(/wp-content/uploads/20\d\d/\d\d/FY{year}-PFEI\.pdf)"
    paths = {m[1] for link in Page(raw).links if (m := re.fullmatch(pattern, link, re.I))}
    if len(paths) != 1:
        raise ValueError("OMB_LINK")
    return "https://www.whitehouse.gov" + paths.pop()


def omb_dates(text, year):
    """OMB lists days only. Never infer a clock from an agency's usual practice."""
    for page in text.split("\f"):
        if (not re.search(rf"PRINCIPAL FEDERAL ECONOMIC INDICATORS FOR\s+{year}\b", page, re.I)
                or not re.search(r"\b" + r"\s+".join(calendar.month_abbr[1:]) + r"\b", page, re.I)):
            continue
        for label, code in OMB_LABELS.items():
            match = re.search(rf"\b{re.escape(label)}([ \t]+\d{{1,2}}){{12}}[ \t]*$", page, re.I | re.M)
            if match:
                for month, day in enumerate(re.findall(r"\d+", match[0]), 1):
                    yield code, dt.date(year, month, int(day))


def bank_dates(raw, month):
    # Require a full date with matching weekday, then an explicit U.S. section.
    html = raw.decode("utf-8-sig", errors="replace")
    html = re.sub(r"</(?:h[1-6]|tr|td|th)>", "<br>", html, flags=re.I)
    current = None
    us = False
    for line in clean(html).splitlines():
        line = line.strip(" •\t")
        if re.match(r"^\w+day,", line, re.I):
            current = None
            us = False
            try:
                day = dt.datetime.strptime(line, "%A, %B %d, %Y").date()
            except ValueError:
                continue
            if month_start(day) == month and day.strftime("%A").lower() == line.split(",")[0].lower():
                current = day
        elif re.fullmatch(r"U\.S\.|USA", line, re.I):
            us = True
        elif current and us:
            found = False
            for item in re.split(r",\s+", line):
                m = re.match(r"^([^()]+?)\s*\((\d{1,2}):(\d\d)\)\s*[-–—]", item)
                if not m:
                    continue
                found = True
                code = BANK_LABELS.get(m[1].strip().lower())
                if code:
                    local = dt.datetime.combine(current, dt.time(int(m[2]), int(m[3])), ZoneInfo(NY))
                    yield code, local
            if not found:
                us = False


def fred_jolts(raw, month):
    """FRED release 192 is JOLTS. FRED's public calendar uses Central time."""
    html = raw.decode("utf-8-sig", errors="replace")
    if "All times are US Central Time" not in flat(html):
        return
    day = None
    for cells in table(html):
        match = re.match(r"^(\w+day) (\w+ \d{1,2}, 20\d\d)\b", cells[0])
        if match:
            day = dt.datetime.strptime(match[2], "%B %d, %Y").date()
            if day.strftime("%A") != match[1]:
                day = None
        elif day and len(cells) > 1 and cells[1].strip() == TITLES["jolts"]:
            clock = dt.datetime.strptime(cells[0], "%I:%M %p").time()
            instant = dt.datetime.combine(day, clock, ZoneInfo("America/Chicago"))
            if month_start(instant.astimezone(ZoneInfo(NY)).date()) == month:
                yield "jolts", instant


def jolts_notices(provider, raw, periods, at):
    """Only explicit ET notices. Do not collapse two different JOLTS issues in a month."""
    html = raw.decode("utf-8-sig", errors="replace")
    if provider == "SignalStack":
        if "Job Openings and Labor Turnover Survey" not in flat(html):
            return
        candidates = (" ".join(cells[:2]) for cells in table(html)
                      if len(cells) == 3 and re.fullmatch(r"[A-Za-z]+ 20\d\d", cells[2]))
        fmt = "%a, %b %d, %Y %I:%M %p"
    else:
        candidates = re.findall(r"\bNext JOLTS report:\s*([A-Za-z]+, [A-Za-z]+ \d{1,2}, 20\d\d, "
                                r"\d{1,2}:\d\d [ap]\.?m\.? ET)\b", flat(html), re.I)
        fmt = "%A, %B %d, %Y, %I:%M %p"
    for value in candidates:
        if not value.upper().endswith(" ET"):
            continue
        try:
            local = dt.datetime.strptime(value[:-3].replace(".", ""), fmt).replace(tzinfo=ZoneInfo(NY))
        except ValueError:
            continue
        if (local.strftime(fmt[:2]).lower() == value.split(",")[0].lower()
                and local > at and month_start(local.date()) in periods):
            yield "jolts", local


def collect(results, at, get, *, check_all=False):
    """One bounded pass after primary retries, sharing each monthly or annual page."""
    missing = set()
    for row in results:
        family = row["name"].removesuffix("_" + str(at.astimezone(ZoneInfo(NY)).year + 1))
        if family.startswith("bls_"):
            family = "bls"
        data = row.get("data") or {}
        if family in US and (check_all or row["status"] != "PROBE_OK" or data.get("coverage_error")
                             or data.get("parse_error") or data.get("bea_next_at")):
            missing.update(US[family])
    if not missing:
        return []
    periods = months(at)

    def omb():
        index = get(OMB)[0]
        for year in sorted({m.year for m in periods}):
            try:
                url = omb_url(index, year)
                raw = get(url)[0]
                if not raw.startswith(b"%PDF-"):
                    raise ValueError("OMB_FORMAT")
                proc = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, check=True)
                for code, day in omb_dates(proc.stdout.decode("utf-8"), year):
                    if month_start(day) in periods:
                        yield code, day, url
            except SOURCE_ERRORS as exc:
                print("CALENDAR_BACKUP OMB", year, type(exc).__name__)

    def read(job):
        name, month = job
        rows = []
        try:
            if name == "OMB":
                records = omb()
            elif name in JOLTS_MIRRORS:
                url = JOLTS_MIRRORS[name]
                records = ((code, when, url) for code, when in jolts_notices(name, get(url)[0], periods, at))
            else:
                url = scotia_url(month) if name == "Scotia" else fred_url(month)
                parser = bank_dates if name == "Scotia" else fred_jolts
                records = ((code, when, url) for code, when in parser(get(url)[0], month))
            for code, when, url in records:
                if code in missing:
                    rows.append([name, code, when.isoformat(), url])
        except SOURCE_ERRORS as exc:
            print("CALENDAR_BACKUP", name, month, type(exc).__name__, len(rows))
        else:
            print("CALENDAR_BACKUP", name, month, len(rows))
        return rows

    jobs = [("Scotia", m) for m in periods]
    if "jolts" in missing:
        jobs.extend(("FRED", m) for m in periods)
        jobs.extend((name, None) for name in JOLTS_MIRRORS)
    if missing.intersection(OMB_LABELS.values()):
        jobs.append(("OMB", None))
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [row for group in pool.map(read, jobs) for row in group]
