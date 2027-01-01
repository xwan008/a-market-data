"""Offline calendar recovery across the probe, cache, snapshot and model handoff."""
from contextlib import redirect_stdout
import datetime as dt
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import global_digest_calendar_backups as backups
import global_digest_calendars as cal
import global_digest_source_probe as probe
from global_digest_calendar_recovery import load_cache
from global_digest_model_handoff import build
from global_digest_snapshot_research import main as snapshot_main, normalize, stamp

AT = "2027-01-01T19:42:09+08:00"
JAN = dt.date(2027, 1, 1)
BANK = backups.scotia_url(JAN)
PDF = "https://www.whitehouse.gov/wp-content/uploads/2026/10/FY2027-PFEI.pdf"
BLS = "bls_2027_01"
ISSUE = {"jobs": 8, "cpi": 13, "ppi": 14, "jolts": 5, "GDP": 28, "PIO": 28,
         "ISM Manufacturing PMI": 5, "ISM Services PMI": 7, "retail": 15}
OMB_TEXT = """PRINCIPAL FEDERAL ECONOMIC INDICATORS FOR 2027
AGENCY/INDICATORS JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC
The Employment Situation 8 5 5 2 7 4 2 6 3 8 5 3
Consumer Price Index 13 11 10 13 12 10 14 11 14 14 10 10
Gross Domestic Product 28 25 31 29 27 25 29 25 30 28 24 22
Personal Income and Outlays 28 25 31 29 27 25 29 25 30 28 24 22
"""
BANK_HTML = b"""<h3>TUESDAY, JANUARY 5, 2027</h3><strong>U.S.</strong><br>ISM Manufacturing Index (10:00)&ndash;Dec
<p>CANADA</p><p>CPI (8:30)-Dec</p>
<h4>THURSDAY, JANUARY 7, 2027</h4><p>U.S.</p><p>ISM Non-Manufacturing Composite (10:00)-Dec</p>
<p>FRIDAY, JANUARY 8, 2027</p><p>U.S.</p><p>Employment Report (8:30)-Dec</p>
<p>FRIDAY, JANUARY 15, 2027</p><p>U.S.</p><p>Retail Sales (8:30)-Dec, Trade Price Indices (8:30)-Dec</p>
<p>THURSDAY, JANUARY 28, 2027</p><p>U.S.</p><p>Personal Income &amp; Spending (8:30)-Dec</p><p>GDP (8:30)-4Q A</p>"""
FRED_HTML = b"""<table><tr><th>Tuesday January 05, 2027</th></tr>
<tr><td>9:00 am</td><td><a>Job Openings and Labor Turnover Survey</a></td></tr></table>
All times are US Central Time."""
MIRRORS = {
    "SignalStack": (b"Job Openings and Labor Turnover Survey<table><tr><td>Tue, Jan 5, 2027</td>"
                    b"<td>10:00 a.m. ET</td><td>November 2026</td></tr></table>"),
    "EconomicData": b"Next JOLTS report: Tuesday, January 5, 2027, 10:00 am ET",
}


def timed(code, day=None, hour=None):
    clock = hour or ("10:00" if code.startswith("ISM") or code == "jolts" else "08:30")
    return f"2027-01-{day or ISSUE[code]:02}T{clock}:00-05:00"


def standby(code, day=None, hour=None):
    return ["Scotia", code, timed(code, day, hour), BANK]


def primary(code, day=None):
    return {"title": backups.TITLES[code], "region": "US", "source_url": "https://www.bls.gov/",
            "schedule_kind": "official_calendar", "beijing_at": stamp(timed(code, day)).astimezone(cal.BJ).isoformat()}


def run(sources, extra=(), old=None, at=AT):
    results = []
    for name, data in sources.items():
        result = dict(name=name, source="fixture", finished_at=at, started_at=at,
                      status="PROBE_OK" if data is not None else "PROBE_FAILED", data=data,
                      errors=[] if data is not None else ["HTTP_403"])
        results.append(result)
    raw = dict(schema_version=3, results=results, started_at=at, finished_at=at, calendar_backups=list(extra))
    out = {}
    snap = normalize(raw, stamp(at), calendar_cache=old or {}, cache_out=out)
    final = build(snap)
    assert final["research_budget"]["status"] == "OK"
    assert out["version"] == 1
    return final["research_view"], json.loads(json.dumps(out["entries"]))


class IndependentCalendars(unittest.TestCase):
    def test_omb_missing_or_failed_first_year_does_not_skip_next_pdf(self):
        older = PDF.replace("FY2027", "FY2026")
        for prefix in ("", f'<a href="{older}">2026</a>'):
            def get(url):
                if url == backups.OMB:
                    return (prefix + f'<a href="{PDF}">2027</a>').encode(), "text/html"
                if url == PDF:
                    return b"%PDF-fixture", "application/pdf"
                raise TimeoutError()
            with patch.object(backups.subprocess, "run") as reader:
                reader.return_value.stdout = OMB_TEXT.encode()
                failed = [dict(name="intl_bea_2027", status="PROBE_FAILED")]
                at = "2026-12-30T19:40:00+08:00"
                extra = backups.collect(failed, stamp(at), get)
            self.assertCountEqual(extra, [["OMB", code, "2027-01-28", PDF] for code in ("GDP", "PIO")])
            view, _ = run({"intl_bea": None, "intl_bea_2027": None}, extra, at=at)
            self.assertEqual(set(view["calendar_errors"]), {"intl_bea"})

    def test_month_country_series_and_weekday(self):
        rows = dict(backups.bank_dates(BANK_HTML, JAN))
        self.assertEqual(set(rows), {"jobs", "retail", "GDP", "PIO", *cal.ISM_SERIES})
        self.assertEqual(rows["jobs"].isoformat(), timed("jobs"))
        self.assertNotIn("jobs", dict(backups.bank_dates(BANK_HTML.replace(b"FRIDAY,", b"SUNDAY,"), JAN)))
        self.assertFalse(list(backups.bank_dates(BANK_HTML, dt.date(2026, 1, 1))))

    def test_omb_year_and_month_alignment_never_invent_time(self):
        self.assertEqual(backups.omb_url(f'<a href="{PDF}">'.encode(), 2027), PDF)
        with self.assertRaises(ValueError):
            backups.omb_url(f'<a href="{PDF.replace("www.whitehouse.gov","example.org")}">'.encode(), 2027)
        self.assertFalse(list(backups.omb_dates(OMB_TEXT, 2026)))
        self.assertEqual(len(list(backups.omb_dates(OMB_TEXT, 2027))), 48)
        self.assertFalse(any(k == "jobs" for k, _ in backups.omb_dates(OMB_TEXT.replace("8 5 5", "8 5"), 2027)))

    def test_fred_requires_central_time_and_correct_month(self):
        rows = list(backups.fred_jolts(FRED_HTML, JAN))
        self.assertEqual(rows[0][1].astimezone(cal.BJ).isoformat(), "2027-01-05T23:00:00+08:00")
        self.assertFalse(list(backups.fred_jolts(FRED_HTML.replace(b"Central", b"Eastern"), JAN)))
        self.assertFalse(list(backups.fred_jolts(FRED_HTML, JAN.replace(month=2))))

    def test_request_once_per_gap_not_per_item(self):
        pages = {BANK: BANK_HTML, backups.OMB: f'<a href="{PDF}">'.encode(),
                 PDF: b"%PDF-fixture", backups.fred_url(JAN): FRED_HTML}
        pages.update({url: MIRRORS[name] for name, url in backups.JOLTS_MIRRORS.items()})
        calls = []
        def get(url):
            calls.append(url)
            return pages[url], ""
        ok = [{"name": "intl_ism", "status": "PROBE_OK"}]
        self.assertFalse(backups.collect(ok, stamp(AT), get))
        self.assertFalse(calls)
        failed = [dict(name=k, status="PROBE_FAILED") for k in (BLS, "intl_bea", "intl_ism")]
        with patch.object(backups.subprocess, "run") as reader:
            reader.return_value.stdout = OMB_TEXT.encode()
            extra = backups.collect(failed, stamp(AT), get)
        self.assertCountEqual(calls, pages.keys())
        self.assertEqual({v[0] for v in extra}, {"FRED", "OMB", "Scotia", *MIRRORS})
        view, _ = run({"intl_ism": None, "intl_bea": None}, extra)
        self.assertFalse(view["calendar_errors"])
        self.assertEqual([r[0] for r in view["calendar"]], list(cal.ISM_SERIES))

    def test_bad_backup_is_isolated(self):
        def get(url):
            if url == BANK:
                return BANK_HTML, ""
            raise TimeoutError()
        extra = backups.collect([dict(name=BLS, status="PROBE_FAILED")], stamp(AT), get)
        self.assertEqual([v[1] for v in extra], ["jobs"])
        with patch.object(probe, "urlopen") as request:
            response = request.return_value.__enter__.return_value
            response.geturl.return_value = "https://example.org/other"
            with self.assertRaises(probe.URLError):
                probe.get(BANK)
            response.read.assert_not_called()


class CalendarRecovery(unittest.TestCase):
    def test_ism_contradictory_table_or_notice_cannot_be_filled_by_history_or_bank(self):
        name = "intl_ism"
        mfg, services = cal.ISM_SERIES
        key = "2027-01/" + mfg
        _, old = run({name: {"events": [primary(mfg), primary(services)]}})
        annual = (b"<h3>2027 ISM</h3><table><tr><th>Month</th><th>Manufacturing PMI</th>"
                  b"<th>Services PMI</th></tr><tr><td>January</td><td>5</td><td>7</td></tr>"
                  b"<tr><td>January</td><td>4</td><td>7</td></tr></table>")
        notice = (b"The next ISM Manufacturing PMI Report featuring December 2026 data "
                  b"will be released at 10:00 a.m. ET on Tuesday, January 5, 2027.")
        both = notice + b" " + notice.replace(b"Tuesday, January 5", b"Monday, January 4")
        def collect(page, monthly):
            def get(url):
                if url == cal.SOURCES["ism"][2]:
                    return page, "text/html"
                if url.endswith("pmi/november/") and monthly:
                    return monthly, "text/html"
                raise TimeoutError()
            return cal.collect_ism(get, JAN, JAN.replace(day=8), False)
        blank = annual.replace(b">5<", b"><").replace(b">4<", b"><")
        for data in (collect(annual, None), collect(blank, both)):
            view, cache = run({name: data}, [standby(mfg)], old)
            self.assertEqual([r[0] for r in view["calendar"]], [services])
            self.assertEqual(view["calendar_recovery"][name]["conflicts"], [key])
            self.assertEqual([r[1] for r in view["ism_monthly_rechecks"]], [mfg])
            self.assertNotIn(key, cache)
            resolved, fresh = run({name: collect(annual, notice)}, old=cache)
            self.assertFalse(resolved["calendar_errors"])
            self.assertIn(key, fresh)
            self.assertNotIn("blocked/" + key, fresh)

    def test_cancelled_bls_event_stays_out_until_issuer_reconfirms(self):
        at = "2027-01-04T19:40:00+08:00"
        key = "2027-01/jolts"
        events = [primary(code) for code in backups.US["bls"]]
        _, old = run({BLS: {"events": events}}, at=at)
        cancelled = (b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20270105T150000Z\n"
                     b"STATUS:CANCELLED\nSUMMARY:JOLTS\nEND:VEVENT\nEND:VCALENDAR")
        mirror = [{**e, "source_url": probe.bls_url(2027, 1, probe.BLS_MIRROR)} for e in events]
        fred = [["FRED", "jolts", timed("jolts"), backups.fred_url(JAN)]]
        for raw in (cancelled, cancelled.replace(b"DTSTART:20270105T150000Z", b"DTSTART;VALUE=DATE:20270105")):
            with patch.object(probe, "bls_month", side_effect=[TimeoutError(), {"events": mirror}]):
                data = probe.bls_calendar((2027, 1), JAN, JAN.replace(day=11), lambda url: (raw, "text/calendar"))
            view, cache = run({BLS: data}, fred, old, at)
            self.assertEqual(view["calendar_errors"][BLS], ["BLS_RELEASE_CANCELLED"])
            self.assertEqual([r[0] for r in view["calendar"]], ["Employment Situation"])
            self.assertNotIn(key, cache)
            later = "2027-01-05T07:40:00+08:00"
            for unavailable in (None, {"events": mirror}):
                view, kept = run({BLS: unavailable}, fred, cache, later)
                self.assertIn(BLS, view["calendar_rechecks"])
                self.assertEqual([r[0] for r in view["calendar"]], ["Employment Situation"])
                self.assertEqual(kept["blocked/" + key]["verified_at"], at)
            revised = [*events[:-1], primary("jolts", 6)]
            view, fresh = run({BLS: {"events": revised}}, fred, cache, later)
            self.assertFalse(view["calendar_errors"])
            self.assertEqual(view["calendar"][0][1], "2027-01-06T23:00:00+08:00")
            self.assertNotIn("blocked/" + key, fresh)

    def test_ical_explicit_replacement_survives_old_time_cancellation(self):
        raw = (b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20270105T150000Z\nSUMMARY:JOLTS\n"
               b"STATUS:CANCELLED\nEND:VEVENT\nBEGIN:VEVENT\nDTSTART:20270106T150000Z\n"
               b"SUMMARY:JOLTS\nEND:VEVENT\nEND:VCALENDAR")
        for feed in (raw, raw.replace(b"DTSTART:20270105T150000Z", b"DTSTART;VALUE=DATE:20270105")):
            with patch.object(probe, "bls_month", side_effect=TimeoutError):
                data = probe.bls_calendar((2027, 1), JAN, JAN.replace(day=8), lambda url: (feed, "text/calendar"))
            view, _ = run({BLS: data}, [standby(c) for c in ("jobs", "cpi", "ppi")])
            self.assertFalse(view["calendar_errors"])
            self.assertEqual([r[1] for r in view["calendar"]], ["2027-01-06T23:00:00+08:00"])

    def test_jolts_requires_two_matching_secondary_notices_in_absence_of_fred(self):
        def get(url):
            for name, link in backups.JOLTS_MIRRORS.items():
                if url == link:
                    return MIRRORS[name], "text/html"
            raise TimeoutError()
        extra = backups.collect([dict(name=BLS, status="PROBE_FAILED")], stamp(AT), get)
        self.assertEqual(len(extra), 2)
        other = [standby(code) for code in ("jobs", "cpi", "ppi")]
        view, old = run({BLS: None}, other + extra)
        self.assertEqual(view["calendar_status"][BLS], "PROBE_OK")
        self.assertEqual(view["calendar"][0][1], "2027-01-05T23:00:00+08:00")
        self.assertEqual(old["2027-01/jolts"]["data"]["expires"], view["calendar"][0][1])
        view, _ = run({BLS: None}, other + extra[:1])
        self.assertEqual(view["calendar_status"][BLS], "COVERAGE_LIMITED")
        self.assertFalse(view["calendar"])
        extra[1][2] = timed("jolts", 6)
        view, _ = run({BLS: None}, other + extra)
        self.assertEqual(view["calendar_errors"][BLS], ["CALENDAR_BACKUP_CONFLICT"])
        self.assertFalse(view["calendar"])

    def test_jolts_mirrors_reject_weekday_mismatch_and_expiry(self):
        for provider, raw in MIRRORS.items():
            wrong_day = raw.replace(b"Tuesday,", b"Wednesday,").replace(b"Tue,", b"Wed,")
            for other in (wrong_day, raw.replace(b" ET", b" PT"), raw.replace(b"10:00", b"25:00")):
                self.assertFalse(list(backups.jolts_notices(provider, other, [JAN], stamp(AT))))
            self.assertFalse(list(backups.jolts_notices(provider, raw, [JAN], stamp(timed("jolts")))))

    def test_cli_uses_only_the_previous_calendar_file(self):
        with tempfile.TemporaryDirectory() as folder:
            probe_path, snapshot, cache = (Path(folder) / name for name in ("probe", "snapshot", "cache"))
            argv = ["snapshot", "--probe", str(probe_path), "--output", str(snapshot),
                    "--calendar-cache-in", str(cache), "--calendar-cache-out", str(cache)]
            for at, status in [(AT, "PROBE_OK"), ("2027-01-02T07:40:00+08:00", "PROBE_FAILED")]:
                row = dict(name="intl_ism", source="fixture", finished_at=at, started_at=at,
                           status=status, errors=["HTTP_403"], data=None)
                if status == "PROBE_OK":
                    row.update(errors=[], data={"events": [primary(code) for code in cal.ISM_SERIES]})
                probe_path.write_text(json.dumps(dict(schema_version=3, results=[row], started_at=at,
                                                      finished_at=at, calendar_backups=[])))
                with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()), \
                        patch("global_digest_session_review.session_reference", side_effect=ValueError):
                    snapshot_main()
                view = build(json.loads(snapshot.read_text()))["research_view"]
                snapshot.unlink()
                self.assertEqual(len(view["calendar"]), 2)
                self.assertEqual(len(load_cache(cache)), 2)
            self.assertEqual(view["calendar_recovery"]["intl_ism"]["used"]["2027-01/ISM Services PMI"],
                             ["cache", AT])

    def test_cold_start_recovers_only_verified_slots(self):
        view, _ = run({BLS: None}, [standby("jobs"), standby("cpi"), standby("ppi")])
        self.assertEqual(view["calendar_status"][BLS], "COVERAGE_LIMITED")
        self.assertEqual(view["calendar_recovery"][BLS]["missing"], ["2027-01/jolts"])
        self.assertIn(BLS, view["calendar_rechecks"])
        self.assertFalse(view["calendar"])  # 08:30 ET on Jan 8 is beyond the exact window.
        extra = [standby(c) for c in ("jobs", "cpi", "ppi")]
        extra.append(["FRED", "jolts", "2027-01-05T09:00:00-06:00", backups.fred_url(JAN)])
        view, _ = run({BLS: None}, extra)
        self.assertEqual(view["calendar_status"][BLS], "PROBE_OK")
        self.assertNotIn("calendar_rechecks", view)
        self.assertEqual(view["calendar"][0][1], "2027-01-05T23:00:00+08:00")

    def test_omb_day_can_exclude_but_never_fabricate_a_release_time(self):
        dates = [["OMB", k, "2027-01-28", PDF] for k in ("GDP", "PIO")]
        view, _ = run({"intl_bea": None}, dates)
        self.assertFalse(view["calendar_errors"])
        view, _ = run({"intl_bea": None}, dates, at="2027-01-25T12:00:00+08:00")
        self.assertIn("intl_bea", view["calendar_errors"])
        self.assertFalse(view["calendar"])

    def test_contradictory_sources_withhold_only_disputed_series(self):
        extra = [standby("GDP"), standby("PIO"), ["OMB", "GDP", "2027-01-27", PDF]]
        view, cache = run({"intl_bea": None}, extra, at="2027-01-25T12:00:00+08:00")
        self.assertEqual([r[0] for r in view["calendar"]], ["Personal Income and Outlays"])
        self.assertEqual(view["calendar_recovery"]["intl_bea"]["conflicts"], ["2027-01/GDP"])
        self.assertNotIn("2027-01/GDP", cache)

    def test_official_update_wins_then_cache_cannot_renew_itself(self):
        code = "retail"
        name = "intl_census_retail"
        _, old = run({name: {"events": [primary(code, 4)]}})
        view, revised = run({name: {"events": [primary(code, 6)]}}, [standby(code, 4)], old)
        self.assertEqual(len(view["calendar"]), 1)
        self.assertTrue(view["calendar"][0][1].startswith("2027-01-06"))
        view, kept = run({name: None}, old=revised, at="2027-01-03T19:42:09+08:00")
        self.assertEqual(revised, kept)
        self.assertEqual(view["calendar_recovery"][name]["used"]["2027-01/retail"], ["cache", AT])
        self.assertTrue(view["calendar"][0][1].startswith("2027-01-06"))
        view, dropped = run({name: None}, old=kept, at="2027-01-03T19:42:10+08:00")
        self.assertFalse(view["calendar"])
        self.assertIn(name, view["calendar_errors"])
        self.assertFalse(dropped)
        _, dropped = run({name: {"events": []}}, old=revised)
        self.assertFalse(dropped)

    def test_rolling_window_uses_unfiltered_history(self):
        _, old = run({BLS: {"events": [primary(k) for k in backups.US["bls"]]}})
        view, _ = run({BLS: None}, old=old, at="2027-01-02T07:40:00+08:00")
        self.assertEqual(len(view["calendar"]), 2)
        self.assertFalse(view["calendar_errors"])
        view, written = run({BLS: None}, [standby("jolts", 6)], old)
        self.assertEqual(view["calendar_errors"][BLS], ["CALENDAR_BACKUP_CONFLICT"])
        self.assertNotIn("2027-01/jolts", written)
        self.assertFalse(view["calendar"])

    def test_expired_bea_notice_cannot_prove_empty(self):
        events = [primary(code, 2) for code in ("GDP", "PIO")]
        data = {"events": events, "bea_next_at": dict(zip(("GDP", "PIO"), [e["beijing_at"] for e in events]))}
        _, old = run({"intl_bea": data})
        self.assertEqual(len(old), 2)
        for value in (None, data):
            view, kept = run({"intl_bea": value}, old=old, at="2027-01-02T22:00:00+08:00")
            self.assertIn("intl_bea", view["calendar_errors"])
            self.assertFalse(kept)

    def test_cache_damage_future_and_untrusted_links(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cache"
            self.assertFalse(load_cache(path))
            for raw in ("bad", "null", '{"version":2,"entries":{"key":1}}'):
                path.write_text(raw)
                self.assertFalse(load_cache(path))
        name = "intl_ism"
        _, old = run({name: {"events": [primary(c) for c in cal.ISM_SERIES]}})
        view, _ = run({name: None}, old=old, at="2027-01-01T10:00:00+08:00")
        self.assertFalse(view["calendar"])
        for item in old.values():
            item["data"]["events"][0]["title"] = "damaged"
        fake = standby("ISM Services PMI")
        fake[-1] = "https://example.org/"
        view, _ = run({name: None}, [fake], old)
        self.assertFalse(view["calendar"])
        self.assertIn(name, view["calendar_rechecks"])

    def test_bls_explicit_conflict_never_filled_by_cache(self):
        _, old = run({BLS: {"events": [primary(k) for k in backups.US["bls"]]}})
        view, new = run({BLS: {"events": [], "coverage_error": "BLS_TIME_CONFLICT"}}, [standby("jobs")], old)
        self.assertFalse(new)
        self.assertEqual(view["calendar_errors"][BLS], ["BLS_TIME_CONFLICT"])

    def test_annual_key_rollover_date_precision_and_meeting_ranges(self):
        sources = {
            "customs_annual_schedule_2027": {"year": 2027, "source_url": "https://www.customs.gov.cn/",
                "schedule_kind": "official_annual_calendar", "events": [
                    {"title": "中国海关统计快讯", "beijing_date": "2027-01-05"}]},
            "fed_meeting_calendar_2027": {"year": 2027, "source_url": probe.FED_CAL, "events": [
                {"title": "FOMC meeting", "local_start_date": "2027-01-05", "local_end_date": "2027-01-06",
                 "timezone": cal.NY, "projection": True}]},
        }
        _, old = run(sources, at="2026-12-31T19:40:00+08:00")
        view, _ = run({"customs_annual_schedule": None, "fed_meeting_calendar": None}, old=old)
        self.assertFalse(view["calendar_errors"])
        self.assertEqual([r[1] for r in view["calendar"]], [None, None])
        self.assertEqual({r[6]["time_precision"] for r in view["calendar"]}, {"local_date_range", "date"})

    def test_central_bank_short_horizon_not_reused(self):
        row = cal.event("boe", "Bank of England MPC decision", JAN.replace(day=7))
        _, old = run({"intl_boe": {"events": [row]}})
        view, _ = run({"intl_boe": None}, old=old)
        self.assertTrue(view["calendar_errors"])
        self.assertFalse(view["calendar"])


if __name__ == "__main__":
    unittest.main()
