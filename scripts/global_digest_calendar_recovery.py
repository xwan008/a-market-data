"""Calendar-only history. Never consume yesterday's digest, news or prices."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from global_digest_calendar_backups import JOLTS_MIRRORS, US, TITLES, fred_url, scotia_url, months, month_start
from global_digest_calendars import (BJ, NY, BEA_CORE, BLS_CORE, BLS_MIRROR, SOURCES, bea_coverage_error,
                                     last_day, local_dates)

TTL = dt.timedelta(hours=48)
ANNUAL = {"nbs_annual_schedule": "Asia/Shanghai", "customs_annual_schedule": "Asia/Shanghai",
          "fed_meeting_calendar": NY}
POLICY = {"intl_ecb", "intl_boj", "intl_boe"}
ERRORS = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError)


def load_cache(path):
    try:
        if path and path.stat().st_size <= 1_000_000:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if obj.get("version") == 1 and isinstance(obj.get("entries"), dict):
                return obj["entries"]
    except (OSError, *ERRORS):
        pass
    return {}


def checksum(key, verified, data):
    raw = json.dumps([key, verified, data], sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def entry(key, verified, data):
    return {"verified_at": verified, "data": data, "checksum": checksum(key, verified, data)}


def previous(cache, key, cutoff):
    try:
        prior = cache[key]
        at, data = prior["verified_at"], prior["data"]
        age = cutoff - dt.datetime.fromisoformat(at)
        if dt.timedelta(0) <= age <= TTL and checksum(key, at, data) == prior["checksum"]:
            return prior
    except ERRORS:
        pass
    return None


def family(name):
    return re.sub(r"_20\d\d(?:_\d\d)?$", "", name)


def series(fam, item):
    title = item["title"]
    if fam == "intl_ism":
        return title if title in US[fam] else None
    if fam == "intl_census_retail":
        return "retail" if title.startswith("Advance retail sales") else None
    match = (BLS_CORE if fam == "bls" else BEA_CORE).match(title)
    return match.lastgroup if match else None


def by_slot(rows):
    """Key external evidence by US release month and metric, never by date alone."""
    slots = {}
    for row in rows:
        try:
            provider, code, raw, url = row
            if code not in TITLES:
                continue
            if provider == "OMB":
                if not re.fullmatch(r"https://www\.whitehouse\.gov/wp-content/uploads/20\d\d/\d\d/FY20\d\d-PFEI\.pdf", url, re.I):
                    continue
                day = dt.date.fromisoformat(raw)
                if f"FY{day.year}" not in url.upper():
                    continue
                when = None
            else:
                instant = dt.datetime.fromisoformat(raw)
                if not instant.tzinfo:
                    continue
                day = instant.astimezone(ZoneInfo(NY)).date()
                month = month_start(day)
                if not ((provider == "Scotia" and url == scotia_url(month)) or
                        (provider in JOLTS_MIRRORS and code == "jolts" and url == JOLTS_MIRRORS[provider]) or
                        (provider == "FRED" and code == "jolts" and url == fred_url(month))):
                    continue
                when = instant.astimezone(BJ).isoformat()
            slot = (month_start(day), code)
            slots.setdefault(slot, []).append((provider, day, when, url))
        except ERRORS:
            continue
    return slots


def choose(slot, evidence, prior, cutoff):
    """A new official reading supersedes history upstream. A backup cannot overrule a disagreement."""
    _, code = slot
    cached = prior["data"]["events"] if prior else []
    days = {day for _, day, _, _ in evidence}
    clocks = {when for _, _, when, _ in evidence if when}
    if len(days) > 1 or len(clocks) > 1:
        return "conflict", []
    if cached and evidence:
        if ({last_day(e, NY) for e in cached} != days or
                (clocks and {e["beijing_at"] for e in cached} != clocks)):
            return "conflict", []
    if clocks:
        providers = {r[0] for r in evidence if r[2]}
        if code == "jolts" and "FRED" not in providers and not JOLTS_MIRRORS.keys() <= providers:
            return ("cache", cached) if cached else (None, [])
        preferred = ("FRED" if "FRED" in providers else "SignalStack") if code == "jolts" else "Scotia"
        provider, _, when, url = next(r for r in evidence if r[0] == preferred)
        if provider in JOLTS_MIRRORS:
            if dt.datetime.fromisoformat(when) <= cutoff:
                return None, []
            provider = "SignalStack+EconomicData"
        event = dict(title=TITLES[code], region="US", beijing_at=when, source_url=url,
                     schedule_kind="independent_calendar")
        return provider, [event]
    if cached:
        return "cache", cached
    if days:
        # A date without a clock only excludes days wholly outside the window.
        start = dt.datetime.combine(next(iter(days)), dt.time(), ZoneInfo(NY))
        if start + dt.timedelta(days=1) <= cutoff or start > cutoff.astimezone(BJ) + dt.timedelta(days=7):
            return "OMB", []
    return None, []


def recover_us(row, fam, start, cutoff, slots, old, new):
    name = row["name"]
    data = row.get("data") or {}
    year = int(name[-4:]) if fam == "intl_bea" and name != fam else start.astimezone(ZoneInfo(NY)).year
    periods = [m for m in months(cutoff)
               if (fam != "bls" or name == m.strftime("bls_%Y_%m")) and
               (fam != "intl_bea" or m.year == year)]
    healthy = row["status"] == "PROBE_OK" and not data.get("coverage_error") and not data.get("parse_error")
    notices = data.get("bea_next_at", {})
    if notices:
        try:
            healthy = healthy and not bea_coverage_error(notices, cutoff)
        except ValueError:
            healthy = False
    primary = data.get("events", []) if row["status"] == "PROBE_OK" and not data.get("parse_error") else []
    if notices:
        primary = [e for e in primary if dt.datetime.fromisoformat(e["beijing_at"]) > cutoff]
    grouped = {}
    for item in primary:
        code = series(fam, item)
        if code:
            grouped.setdefault((month_start(last_day(item, NY)), code), []).append(item)
    # Withdrawal and confirmed rescheduling invalidate old entries, including empty months.
    gap = data.get("coverage_error", "")
    blocked_slots = set(data.get("blocked_slots", []))
    blocked = (not blocked_slots and "CONFLICT" in gap) or any("CONFLICT" in error for error in row.get("errors", []))
    added, audit, missing, conflicts = [], {}, [], []
    official_review = False
    for month in periods:
        for code in US[fam]:
            slot = (month, code)
            key = f"{month:%Y-%m}/{code}"
            items = grouped.get(slot, [])
            # Keep only a short-lived veto, never a disputed time. Fresh issuer
            # confirmation clears it. Outages must not reset the veto's age.
            veto = "blocked/" + key
            marker = previous(old, veto, cutoff)
            if key in blocked_slots:
                marker = entry(veto, row["observed_at"], {"reason": gap})
            elif marker and items and all(e["source_url"].startswith(BLS_MIRROR + "/") for e in items):
                # A mirror may still carry the old table after an official cancellation.
                primary = [event for event in primary if event not in items]
                healthy = False
            elif items or healthy:
                marker = None
            if marker:
                new[veto] = marker
                conflicts.append(key)
                official_review = True
                continue
            if items:
                if not blocked:
                    payload = {"events": items}
                    if code in notices:
                        payload["expires"] = notices[code]
                    new[key] = entry(key, row["observed_at"], payload)
                continue
            if healthy or (code in notices and dt.datetime.fromisoformat(notices[code]) > cutoff):
                continue
            if blocked:
                missing.append(key)
                continue
            prior = previous(old, key, cutoff)
            if prior and prior["data"].get("expires") and dt.datetime.fromisoformat(prior["data"]["expires"]) <= cutoff:
                prior = None
            if code in notices:  # An expired current notice invalidates older evidence.
                prior = None
            method, events = choose(slot, slots.get(slot, []), prior, cutoff)
            if method == "conflict":
                conflicts.append(key)
            elif not method:
                missing.append(key)
            else:
                verified = prior["verified_at"] if method == "cache" else cutoff.isoformat()
                audit[key] = [method, verified]
                added.extend({**item, "calendar_verified_at": verified} for item in events)
                if method == "SignalStack+EconomicData":
                    new[key] = entry(key, verified, {"events": events, "expires": events[0]["beijing_at"]})
                elif events and (method == "FRED" or (method == "Scotia" and any(r[0] == "OMB" for r in slots[slot]))):
                    new[key] = entry(key, verified, {"events": events})
                elif prior:
                    new[key] = prior  # A cache hit never renews the original verification.
    if healthy or blocked or not (audit or conflicts):
        return
    merged = {**data, "events": [*primary, *added]}
    for key in ("coverage_error", "parse_error", "bea_next_at"):
        merged.pop(key, None)
    if official_review:
        merged["coverage_error"] = gap if blocked_slots and gap else "CALENDAR_OFFICIAL_RECHECK"
    elif missing or conflicts:
        merged["coverage_error"] = "CALENDAR_BACKUP_CONFLICT" if conflicts else "CALENDAR_PARTIAL_RECOVERY"
    row.update(status="PROBE_OK", data=merged, errors=[], recovery={
        "used": audit, "missing": missing, "conflicts": conflicts})


def recover_table(row, fam, start, cutoff, old, new):
    """Cache complete annual tables or an entire meeting calendar, not the filtered seven days."""
    if fam in ANNUAL:
        zone = ANNUAL[fam]
        year = int(row["name"][-4:]) if row["name"] != fam else start.astimezone(ZoneInfo(zone)).year
        key = f"{fam}/{year}"
    elif fam in POLICY:
        zone = SOURCES[fam[5:]][1]
        key = fam
    else:
        return
    data = row.get("data") or {}
    if row["status"] == "PROBE_OK":
        if data.get("events") and not data.get("coverage_error") and not data.get("parse_error"):
            new[key] = entry(key, row["observed_at"], data)
        return
    if any("CONFLICT" in e or "CHANGED" in e for e in row.get("errors", [])):
        return
    prior = previous(old, key, cutoff)
    if not prior:
        return
    cached = prior["data"]
    if fam in POLICY:
        through = max(last_day(item, zone) for item in cached["events"])
        if through < local_dates(cutoff, zone)[1]:
            return
    elif cached["year"] != year:
        return
    new[key] = prior
    row.update(status="PROBE_OK", data=cached, errors=[], observed_at=prior["verified_at"],
               recovery={"used": {key: ["cache", prior["verified_at"]]}})


def reconcile(sources, raw_backups, start, cutoff, old):
    slots = by_slot(raw_backups)
    new = {}
    for row in sources:
        fam = family(row["name"])
        pending = {}
        try:
            if dt.datetime.fromisoformat(row["observed_at"]) > cutoff:
                continue
            if fam in US:
                recover_us(row, fam, start, cutoff, slots, old, pending)
            else:
                recover_table(row, fam, start, cutoff, old, pending)
        except ERRORS:
            # A bad calendar must not remove other sources or block the digest.
            continue
        new.update(pending)
    return {"version": 1, "entries": new}
