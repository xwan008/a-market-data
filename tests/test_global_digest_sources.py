"""Offline end-to-end tests for official calendars and news handoff."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import global_digest_calendars as cal
import global_digest_source_probe as probe
from global_digest_model_handoff import build
from global_digest_session_review import copper_expected_date
from global_digest_research_budget import references
from global_digest_snapshot_research import normalize, stamp
from global_digest_source_probe import HN_RSS, parse_rss_candidates

CUT = "2026-12-19T23:41:00+00:00"
DAY = dt.date(2026, 12, 20)


def table(*rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row)
                              + "</tr>" for row in rows) + "</table>"


class Calendars(unittest.TestCase):
    @patch("global_digest_source_probe.time.sleep")
    def test_retail_retry_and_calendar_error_handoff(self, sleep):
        valid = table(["November 2026", "December 22, 2026"])
        def collect(second):
            responses = iter([b"<html>unrecognized</html>", second])
            job = next(j for j in cal.jobs(DAY, lambda url: (next(responses), "text/html"))
                       if j[0] == "intl_census_retail")
            return probe.run_one(*job)
        ok = collect(valid.encode())
        self.assertEqual(ok["attempts"], 2)
        self.assertEqual(len(ok["data"]["events"]), 1)
        retail = collect(b"<html>unrecognized</html>")
        ecb = dict(name="intl_ecb", source="fixture", status="PROBE_FAILED", errors=["HTTP_503"]*2)
        rows = [dict(row, started_at=CUT, finished_at=CUT) for row in (retail, ecb)]
        out = build(normalize(dict(schema_version=3, results=rows, started_at=CUT, finished_at=CUT), stamp(CUT)))
        self.assertEqual(out["calendar_errors"], {"intl_ecb":["HTTP_503"]*2, "intl_census_retail":["UNRECOGNIZED_CALENDAR"]})
        self.assertEqual(out["research_view"]["calendar_status"],
                         {"intl_ecb":"PROBE_FAILED", "intl_census_retail":"PARSE_FAILED"})

    def test_reject_markup_before_title_limit_and_related_news(self):
        raw = b"""<rss><channel>
            <item><title><![CDATA[<img src="invalid">]]></title><link>https://example.org/1</link></item>
            <item><title>&amp;lt;script&amp;gt;</title><link>https://example.org/2</link></item>
            <item><title>prefix<svg/></title><link>https://example.org/3</link></item>
            <item><title>2 &lt; 3 &amp; 5</title><link>https://example.org/4</link>
            <news_item><news_item_title>&lt;img&gt;</news_item_title>
            <news_item_url>https://example.org/5</news_item_url></news_item></item>
            </channel></rss>"""
        result = parse_rss_candidates(raw.replace(b"prefix", b"x"*401), HN_RSS)
        self.assertEqual(result["rejected_titles"], 3)
        article, = result["items"]
        self.assertEqual(article["title"], "2 < 3 & 5")
        self.assertEqual(article["related_news"], [])

    def test_sources(self):
        samples = {
            "bea": table(["Year 2026", "", "Release", ""], ["December 23 8:30 AM", "News", "GDP", "View"],
                         ["December 20 8:30 AM", "News", "GDP by County and Personal Income by County", "View"],
                         ["December 20 8:30 AM", "News", "Gross Domestic Product by State", "View"],
                         ["December 26 8:30 AM", "News", "Personal Income and Outlays, November", "View"]),
            "census_retail": "Advance Monthly Retail Trade Report" + table(["November 2026", "December 23, 2026"]),
            "ism": "<h3>2027 ISM PMI Reports Release Dates</h3>" + table(
                ["Month", "Manufacturing PMI", "Services PMI"], ["January", "Tuesday, Jan. 5*", "Thursday, Jan. 7"],
                ["SC Planning Forecast", "Monday, May 17", "Monday, May 17"]),
            "ecb": ("22/12/2026 Governing Council: monetary policy meeting (Day 1) "
                    "23/12/2026 Governing Council: monetary policy meeting (Day 2), followed by press conference "
                    "24/12/2026 Governing Council: non-monetary policy meeting"),
            "boe": ("2026 confirmed dates Thursday 24 December December MPC Summary and minutes "
                    "2027 provisional dates Thursday 7 January January MPC Summary and minutes"),
            "boj": "<h2>2026</h2>" + table(["Date of MPM", "Minutes"], ["Dec. 17 (Thurs.), 18 (Fri.)", "Dec. 28 (Mon.)"]),
        }
        self.assertEqual(set(cal.SOURCES), set(samples))
        rows = {k: cal.parse(k, html.encode(), DAY) for k, html in samples.items()}
        self.assertEqual([r["title"] for r in rows["bea"]], ["GDP", "Personal Income and Outlays, November"])
        self.assertEqual(rows["bea"][0]["beijing_at"], "2026-12-23T21:30:00+08:00")
        self.assertEqual([r["beijing_at"] for r in rows["ism"]], ["2027-01-05T23:00:00+08:00", "2027-01-07T23:00:00+08:00"])
        for key, day in [("ecb", "23"), ("boj", "18"), ("boe", "24")]:
            decision, = rows[key]
            self.assertEqual(decision["local_end_date"], "2026-12-" + day)
            self.assertNotIn("beijing_at", decision)
        self.assertEqual(rows["ecb"][0]["local_start_date"], "2026-12-22")

    def test_bea_full_next_year_and_empty_window(self):
        full = "https://www.bea.gov/news/schedule/full"
        pages = {
            full: table(["Year 2026", "", "Release", ""],
                        ["December 23<br>8:30 AM", "News", "GDP", "<a>View</a>"]),
            cal.BEA_NEXT: table(["Year 2027", "", "Release", ""],
                                ["January 7 8:30 AM", "News", "Personal Income and Outlays", ""]),
        }

        def collect(at):
            def get(url):
                return pages[url].encode(), "text/html"
            jobs = cal.jobs(stamp(at).date(), get, as_of=stamp(at))
            results = [dict(name=name, status="PROBE_OK", data=fn(), source=url, started_at=at, finished_at=at)
                       for name, fn, url in jobs if name.startswith("intl_bea")]
            return build(normalize(dict(schema_version=3, started_at=at, finished_at=at, results=results), stamp(at)))

        before = collect("2026-12-22T07:40:00+08:00")
        self.assertEqual(before["calendar_source_status"], {"intl_bea": "PROBE_OK"})
        self.assertEqual(before["calendar_candidates"][0]["title"], "GDP")
        # At 07:40 Beijing, even the far end of the window is still December in New York.
        morning = collect("2026-12-25T07:40:00+08:00")
        self.assertEqual(morning["calendar_source_status"], {"intl_bea": "PROBE_OK"})
        empty = collect("2026-12-25T19:40:00+08:00")
        self.assertEqual(empty["calendar_candidates"], [])
        self.assertEqual(empty["calendar_source_status"], {"intl_bea": "PROBE_OK", "intl_bea_2027": "PROBE_OK"})
        jan = "2027-01-01T07:40:00+08:00"  # Still December in New York.
        trade, = collect(jan)["calendar_candidates"]
        self.assertEqual((trade["title"], trade["beijing_at"], trade["source_url"]),
                         ("Personal Income and Outlays", "2027-01-07T21:30:00+08:00", cal.BEA_NEXT))
        pages[full] = pages[cal.BEA_NEXT]
        partial = collect(jan)
        self.assertEqual(partial["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR"]})
        self.assertEqual(partial["calendar_candidates"], [trade])
        self.assertEqual(collect("2027-01-01T19:40:00+08:00")["calendar_source_status"], {"intl_bea": "PROBE_OK"})
        with self.assertRaisesRegex(ValueError, "UNRECOGNIZED_CALENDAR"):
            cal.parse("bea", b"<a>2027 schedule</a>", DAY)

    def test_cross_year_dst_and_failure_isolation(self):
        html = "<h2>2026</h2>" + table(["Date of MPM", "Minutes"], ["Dec. 22 (Tue.), 23 (Wed.)", "-"])
        html += "<h2>2027</h2>" + table(["Date of MPM", "Minutes"], ["Jan. 4 (Mon.), 5 (Tue.)", "-"])
        events = cal.parse("boj", html.encode(), DAY)
        self.assertEqual(events[1]["local_start_date"], "2027-01-04")
        self.assertEqual(cal.event("bea", "GDP", dt.date(2026, 7, 1), dt.time(8, 30))["beijing_at"],
                         "2026-07-01T20:30:00+08:00")
        bad = next(iter(cal.jobs(DAY, lambda url: (b"<html>blocked</html>", "text/html"))))[1]()
        results = [dict(name=name, status="PROBE_OK", data=data, source="fixture", started_at=CUT, finished_at=CUT)
                   for name, data in [("intl_boj", {"events": events}), ("intl_bea", bad)]]
        snap = normalize(dict(schema_version=3, started_at=CUT, finished_at=CUT, results=results), stamp(CUT))
        view = build(snap)["research_view"]
        self.assertEqual(view["calendar_status"]["intl_bea"], "PARSE_FAILED")
        self.assertEqual([r[0] for r in view["calendar"]], ["Bank of Japan monetary policy meeting"])


class CalendarRollover(unittest.TestCase):
    at = "2026-12-25T19:40:00+08:00"
    ism_table = cal.SOURCES["ism"][2]
    ism_base = "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-pmi-reports/"
    ism_january = ("<h3>2027 ISM PMI<sup>&reg;</sup> Reports Release Dates</h3>" + table(
        ["Month", "Manufacturing PMI", "Services PMI"],
        ["January", "Tuesday, Jan. 5<sup>*</sup>", "Thursday, Jan. 7"])).encode()

    january = [
        ["Tuesday, January 05, 2027", "10:00 AM", "JOLTS"],
        ["Friday, January 08, 2027", "08:30 AM", "Employment Situation"],
        ["Wednesday, January 13, 2027", "08:30 AM", "Consumer Price Index"],
        ["Thursday, January 14, 2027", "08:30 AM", "Producer Price Index"],
    ]
    december = [
        ["Tuesday, December 01, 2026", "10:00 AM", "JOLTS"],
        ["Friday, December 04, 2026", "08:30 AM", "Employment Situation"],
        ["Tuesday, December 15, 2026", "08:30 AM", "PPI"],
        ["Thursday, December 10, 2026", "08:30 AM", "CPI"],
    ]

    def handoff(self, jobs, *, cutoff=None):
        with patch.object(probe, "now", return_value=self.at), patch.object(probe.time, "sleep"):
            results = [probe.run_one(*job) for job in jobs]
        cutoff = cutoff or self.at
        snapshot = normalize(dict(schema_version=3, started_at=self.at, finished_at=cutoff,
                                  results=results), stamp(cutoff))
        return build(snapshot)["research_view"]

    def calendar_view(self, pages, *prefixes):
        def get(url):
            if url not in pages:
                raise probe.HTTPError(url, 403, "blocked", {}, None)
            return pages[url], "text/calendar" if url == probe.BLS_ICAL else "text/html"
        with patch.object(probe, "get", side_effect=get):
            return self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0].startswith(prefixes))

    bea_full = cal.SOURCES["bea"][2]
    bea_index = "https://www.bea.gov/news/current-releases"
    gdp = ("https://www.bea.gov/news/2026/gdp-third-estimate-industries-corporate-profits-"
           "state-gdp-and-state-personal-income-3rd")
    income = "https://www.bea.gov/news/2026/personal-income-and-outlays-november-2026"

    def bea_pages(self):
        # New York has rolled over, but the annual page still labels January as 2026.
        self.at = "2027-01-01T19:42:09+08:00"
        notice = b"<strong>Next release:</strong>&nbsp;January 28, 2027, at 8:30 a.m. EST<br>"
        return {
            self.bea_full: table(["Year 2026", "", "Release", ""],
                                 ["January 7 8:30 AM", "News", "U.S. International Trade", ""],
                                 ["January 28 8:30 AM", "News", "GDP (Advance Estimate)", ""],
                                 ["January 28 8:30 AM", "News", "Personal Income and Outlays", ""]).encode(),
            self.bea_index: (
                f'<a href="{self.gdp.removeprefix("https://www.bea.gov")}">GDP (Third Estimate)</a>'
                f'<a href="{self.income}">Personal Income and Outlays, November 2026</a>'
                '<a href="/news/2026/gdp-by-county-2025">GDP by County</a>').encode(),
            self.gdp: notice + b"GDP (Advance Estimate), 4th Quarter and Year 2026",
            self.income: notice + b"Personal Income and Outlays, December 2026",
        }

    def test_bea_rollover_both_next_releases_outside_window(self):
        pages = self.bea_pages()
        with patch.object(probe, "get", side_effect=lambda url: (pages[url], "text/html")) as fetch:
            view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_bea")
        self.assertEqual([c.args[0] for c in fetch.call_args_list],
                         [self.bea_full, self.bea_full, self.bea_index, self.gdp, self.income])
        self.assertEqual(view["calendar_status"], {"intl_bea": "PROBE_OK"})
        self.assertEqual(view["calendar"], [])
        self.assertEqual(view["calendar_errors"], {})
        self.assertNotIn("calendar_rechecks", view)

    def test_bea_valid_or_recovered_table_never_fetches_notices(self):
        wrong = self.bea_pages()[self.bea_full]
        valid = wrong.replace(b"Year 2026", b"Year 2027")
        for responses in ([valid], [wrong, valid]):
            with patch.object(probe, "get", side_effect=[(p, "text/html") for p in responses]) as fetch:
                view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_bea")
            self.assertEqual([c.args[0] for c in fetch.call_args_list], [self.bea_full] * len(responses))
            self.assertEqual(view["calendar_status"], {"intl_bea": "PROBE_OK"})

    def test_bea_notice_window_end_and_simultaneous_releases(self):
        pages = self.bea_pages()
        self.at = "2027-01-21T21:29:59+08:00"
        self.assertFalse(self.calendar_view(pages, "intl_bea")["calendar"])
        self.at = "2027-01-21T21:30:00+08:00"
        view = self.calendar_view(pages, "intl_bea")
        self.assertEqual([(r[0], r[1], r[4]) for r in view["calendar"]], [
            ("GDP", "2027-01-28T21:30:00+08:00", self.gdp),
            ("Personal Income and Outlays", "2027-01-28T21:30:00+08:00", self.income)])
        self.at = "2027-01-28T21:30:00+08:00"
        view = self.calendar_view(pages, "intl_bea")
        self.assertFalse(view["calendar"])
        self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR"]})

    def test_bea_partial_notice_keeps_confirmed_release_only(self):
        pages = self.bea_pages()
        self.at = "2027-01-25T19:40:00+08:00"
        gdp = pages[self.gdp]
        for invalid in (b"Current release: January 28, 2027", pages[self.income],
                        gdp.replace(b"2027", b"2028"), gdp.replace(b"2027", b"2026"),
                        gdp.replace(b"EST", b"EDT"), gdp.replace(b"28,", b"32,"),
                        gdp.replace(b"GDP (Advance Estimate)", b"GDP by County"),
                        gdp + b"<br>" + gdp.replace(b"8:30", b"9:30")):
            with self.subTest(invalid=invalid):
                view = self.calendar_view({**pages, self.gdp: invalid}, "intl_bea")
                self.assertEqual(view["calendar_status"], {"intl_bea": "COVERAGE_LIMITED"})
                self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR_GDP_UNCONFIRMED"]})
                self.assertEqual([r[4] for r in view["calendar"]], [self.income])
        del pages[self.income]
        view = self.calendar_view(pages, "intl_bea")
        self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR_PIO_UNCONFIRMED"]})
        self.assertEqual([r[4] for r in view["calendar"]], [self.gdp])

    def test_bea_notices_are_independent_in_daylight_time(self):
        pages = self.bea_pages()
        self.at = "2027-07-22T19:40:00+08:00"
        pages[self.gdp] = b"Next release: July 28, 2027, at 8:30 a.m. EDT<br>Gross Domestic Product"
        pages[self.income] = b"Next release: July 30, 2027, at 8:30 a.m. ET<br>Personal Income and Outlays"
        view = self.calendar_view(pages, "intl_bea")
        self.assertEqual([r[:2] for r in view["calendar"]], [["GDP", "2027-07-28T20:30:00+08:00"]])
        self.assertFalse(view["calendar_errors"])

    def test_bea_unavailable_or_ambiguous_index_preserves_error(self):
        pages = self.bea_pages()
        for index in (b'', b'<a href="https://example.org/news/2026/gdp-third-estimate">GDP</a>',
                      pages[self.bea_index] + b'<a href="/news/2026/gdp-second-estimate">GDP</a>'
                      b'<a href="/news/2026/personal-income-and-outlays-october">Income</a>', None):
            with self.subTest(index=index):
                def fetch(url):
                    if url == self.bea_full:
                        return pages[url], "text/html"
                    self.assertEqual(url, self.bea_index)
                    if index is None:
                        raise TimeoutError()
                    return index, "text/html"
                with patch.object(probe, "get", side_effect=fetch) as get:
                    view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_bea")
                self.assertEqual(get.call_count, 3)
                self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR"]})
                self.assertFalse(view["calendar"])

    def test_bea_cross_year_notice_does_not_duplicate_other_page(self):
        pages = self.bea_pages()
        self.at = "2027-01-01T07:40:00+08:00"  # New York is still in December.
        pages[cal.BEA_NEXT] = pages[self.bea_full].replace(b"Year 2026", b"Year 2027").replace(b"28", b"5")
        pages[self.bea_full] = pages[cal.BEA_NEXT]
        for url in (self.gdp, self.income):
            pages[url] = pages[url].replace(b"28", b"5")
        view = self.calendar_view(pages, "intl_bea")
        self.assertFalse(view["calendar_errors"])
        self.assertEqual([r[4] for r in view["calendar"]], [cal.BEA_NEXT, cal.BEA_NEXT])

    def test_bea_early_rollover_before_window_reaches_january(self):
        pages = self.bea_pages()
        self.at = "2026-12-25T07:42:09+08:00"  # Both ends are still December in New York.
        pages[self.bea_full] = pages[self.bea_full].replace(b"Year 2026", b"Year 2027")
        view = self.calendar_view(pages, "intl_bea")
        self.assertEqual(view["calendar_status"], {"intl_bea": "PROBE_OK"})
        self.assertFalse(view["calendar_errors"])
        self.assertFalse(view["calendar"])
        pages[self.gdp] = pages[self.gdp].replace(b"2027", b"2028")
        view = self.calendar_view(pages, "intl_bea")
        self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR_GDP_UNCONFIRMED"]})

    def test_bea_notice_expires_during_collection(self):
        pages = self.bea_pages()
        self.at = "2027-01-28T21:29:59+08:00"
        cutoff = "2027-01-28T21:30:00+08:00"

        def collect():
            with patch.object(probe, "get", side_effect=lambda url: (pages[url], "text/html")):
                jobs = [j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_bea"]
                return self.handoff(jobs, cutoff=cutoff)

        view = collect()
        self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR"]})
        self.assertFalse(view["calendar"])
        pages[self.income] = pages[self.income].replace(b"28,", b"29,")
        view = collect()
        self.assertEqual(view["calendar_errors"], {"intl_bea": ["WRONG_BEA_YEAR_GDP_UNCONFIRMED"]})
        self.assertEqual([r[4] for r in view["calendar"]], [self.income])

    def test_bls_complete_markup_missing_entire_series_requires_recheck(self):
        url = probe.bls_url(2027, 1)
        for i, (_, _, title) in enumerate(self.january):
            with self.subTest(missing=title):
                self.at = f"2027-01-{4 if i < 2 else 9:02d}T19:40:00+08:00"
                other = ["Friday, January 08, 2027", "08:30 AM", "Real Earnings"]
                rows = self.january[:i] + self.january[i+1:] + [other]
                html = "Schedule of Selected Releases for January 2027" + table(*rows)
                view = self.calendar_view({url: html.encode()}, "bls_")
                self.assertEqual(view["calendar_status"], {"bls_2027_01": "COVERAGE_LIMITED"})
                self.assertEqual(view["calendar_rechecks"], {"bls_2027_01": url})
                in_window = self.january[:2] if i < 2 else self.january[2:]
                self.assertEqual([r[0] for r in view["calendar"]], [r[2] for r in in_window if r[2] != title])

    def test_bls_ical_later_release_does_not_prove_full_coverage(self):
        self.at = "2027-01-04T19:40:00+08:00"
        ics = (b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20270105T150000Z\nSUMMARY:JOLTS\nEND:VEVENT\n"
               b"BEGIN:VEVENT\nDTSTART:20270113T133000Z\nSUMMARY:CPI\nEND:VEVENT\n"
               b"BEGIN:VEVENT\nDTSTART:20270114T133000Z\nSUMMARY:PPI\nEND:VEVENT\nEND:VCALENDAR")
        view = self.calendar_view({probe.BLS_ICAL: ics}, "bls_")
        self.assertEqual(view["calendar_rechecks"], {"bls_2027_01": probe.bls_url(2027, 1)})
        self.assertEqual([r[0] for r in view["calendar"]], ["JOLTS"])

    def test_conflicting_bls_times_are_withheld_until_official_confirmation(self):
        self.at = "2027-01-04T19:40:00+08:00"
        url = probe.bls_url(2027, 1)
        mirror = probe.bls_url(2027, 1, probe.BLS_MIRROR)
        def page(rows):
            return ("Schedule of Selected Releases for January 2027" + table(*rows)
                    + "Last Modified Date: December 10, 2026").encode()
        early = [self.january[0][0], "09:00 AM", "Job Openings and Labor Turnover Survey for November 2026"]
        for pages in ({url: page(self.january[:1]), mirror: page([early] + self.january[1:])},
                      {url: page(self.january + [early])}):
            view = self.calendar_view(pages, "bls_")
            self.assertEqual(view["calendar_errors"], {"bls_2027_01": ["BLS_TIME_CONFLICT"]})
            self.assertEqual(view["calendar_rechecks"], {"bls_2027_01": url})
            self.assertEqual([r[0] for r in view["calendar"]], ["Employment Situation"])
        recovered = self.calendar_view({url: page(self.january)}, "bls_")
        self.assertNotIn("calendar_rechecks", recovered)
        self.assertEqual(recovered["calendar"][0][:2], ["JOLTS", "2027-01-05T23:00:00+08:00"])

    def test_bls_separate_reference_months_and_coincident_releases_are_not_conflicts(self):
        self.at = "2027-01-04T19:40:00+08:00"
        first = ["Tuesday, January 05, 2027", "10:00 AM", "JOLTS for October 2026"]
        second = ["Friday, January 08, 2027", "08:30 AM", "JOLTS for November 2026"]
        page = "Schedule of Selected Releases for January 2027" + table(
            first, first, second, *self.january[1:])
        view = self.calendar_view({probe.bls_url(2027, 1): page.encode()}, "bls_")
        self.assertNotIn("calendar_rechecks", view)
        self.assertCountEqual([r[0] for r in view["calendar"]], [first[2], second[2], "Employment Situation"])

    def test_ism_missing_date_column_is_not_an_empty_cell(self):
        self.at = "2027-01-04T19:40:00+08:00"
        url = cal.SOURCES["ism"][2]
        for cells, expected in ((["Thursday, Jan. 7"], []), (["Tuesday, Jan. 5*"], []),
                                (["", "Thursday, Jan. 7"], ["ISM Services PMI"]),
                                (["Tuesday, Jan. 5*", ""], ["ISM Manufacturing PMI"])):
            with self.subTest(cells=cells):
                html = "<h3>2027 ISM</h3>" + table(["Month", "Manufacturing PMI", "Services PMI"],
                    ["January", *cells], ["February", "Monday, Feb. 1", "Wednesday, Feb. 3"])
                view = self.calendar_view({url: html.encode()}, "intl_ism")
                self.assertEqual(view["calendar_rechecks"], {"intl_ism": url})
                self.assertEqual([r[0] for r in view["calendar"]], expected)

    def test_bls_truncation_and_missing_time_keep_verified_rows_and_request_month(self):
        self.at = "2027-01-04T19:40:00+08:00"
        url = "https://www.bls.gov/schedule/2027/01_sched_list.htm"
        html = "Schedule of Selected Releases for January 2027" + table(*self.january)
        ics = (b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20270105T150000Z\nSUMMARY:JOLTS\nEND:VEVENT\n"
               b"BEGIN:VEVENT\nDTSTART:20270108T133000Z\nSUMMARY:Employment Situation\n")
        for pages in ({probe.BLS_ICAL: ics}, {probe.BLS_ICAL: ics + b"END:VCALENDAR"},
                      {probe.BLS_ICAL: ics.split(b"END:VEVENT")[0] + b"END:VEVENT\nEND:VCALENDAR"},
                      {url: html.split("Friday")[0].encode()},
                      {url: html.replace("08:30 AM", "", 1).encode()},
                      {url: html.replace("Friday", "Monday").encode()}):
            with self.subTest(pages=pages):
                view = self.calendar_view(pages, "bls_")
                self.assertEqual(view["calendar_status"], {"bls_2027_01": "COVERAGE_LIMITED"})
                self.assertEqual(view["calendar_rechecks"], {"bls_2027_01": url})
                self.assertEqual([r[:2] for r in view["calendar"]], [["JOLTS", "2027-01-05T23:00:00+08:00"]])
        mirror = url.replace(probe.BLS_PRIMARY, probe.BLS_MIRROR)
        recovery = {probe.BLS_ICAL: ics, mirror: (html + "Last Modified Date: November 09, 2026").encode()}
        view = self.calendar_view(recovery, "bls_")
        self.assertEqual([r[4] for r in view["calendar"]], [mirror, mirror])
        self.assertNotIn("calendar_rechecks", view)

    def test_bls_missing_core_time_and_inconsistent_fallback_do_not_hide_gap(self):
        self.at = "2027-01-04T19:40:00+08:00"
        url = probe.bls_url(2027, 1)
        ics = (b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART;VALUE=DATE:20270108\n"
               b"SUMMARY:Employment Situation\nEND:VEVENT\nBEGIN:VEVENT\nDTSTART:20270105T150000Z\n"
               b"SUMMARY:JOLTS\nEND:VEVENT\nEND:VCALENDAR")
        mirror = ("Schedule of Selected Releases for January 2027" + table(
            ["Tuesday, January 05, 2027", "10:00 AM", "Consumer Price Index"]) +
            "Last Modified Date: December 10, 2026")
        view = self.calendar_view({probe.BLS_ICAL: ics,
                                   probe.bls_url(2027, 1, probe.BLS_MIRROR): mirror.encode()}, "bls_")
        self.assertEqual(view["calendar_errors"], {"bls_2027_01": ["BLS_TIME_MISSING"]})
        self.assertEqual(view["calendar_rechecks"], {"bls_2027_01": url})
        self.assertCountEqual([r[0] for r in view["calendar"]], ["JOLTS", "Consumer Price Index"])
        # Even a mirror covering every timed event still needs to account for the undated payrolls row.
        same = mirror.replace("Consumer Price Index", "Job Openings and Labor Turnover Survey")
        view = self.calendar_view({probe.BLS_ICAL: ics,
                                   probe.bls_url(2027, 1, probe.BLS_MIRROR): same.encode()}, "bls_")
        self.assertEqual(view["calendar_rechecks"], {"bls_2027_01": url})
        self.assertEqual([r[0] for r in view["calendar"]], ["JOLTS"])

    @staticmethod
    def notice(sector, period, when):
        return (f"<p>The next ISM<sup>&reg;</sup> {sector} PMI® Report featuring {period} data "
                f"will be released at 10:00 a.m.&nbsp;ET on {when}.</p>").encode()

    def ism_reports(self):
        return {
            self.ism_base + "pmi/october/": self.notice("Manufacturing", "November 2026", "Tuesday, December 1, 2026"),
            self.ism_base + "services/october/": self.notice("Services", "November 2026", "Thursday, December 3, 2026"),
            self.ism_base + "pmi/november/": self.notice("Manufacturing", "December 2026", "Tuesday, January 5, 2027"),
            self.ism_base + "services/november/": self.notice("Services", "December 2026", "Thursday, January 7, 2027"),
        }

    def test_ism_and_bea_reject_cross_site_response(self):
        with patch.object(probe, "urlopen") as request:
            response = request.return_value.__enter__.return_value
            response.geturl.return_value = "https://example.org/redirect"
            for url in (self.ism_table, cal.ISM_NEWSROOM, self.bea_index, self.gdp, self.income):
                with self.assertRaises(probe.URLError):
                    probe.get(url)
            response.read.assert_not_called()

    def test_ism_two_table_formats_and_no_redundant_requests(self):
        self.at = "2026-12-30T19:40:00+08:00"
        old = ("<h3>2026 ISM PMI Reports Release Dates</h3>" + table(
            ["Month", "Manufacturing PMI", "Services PMI"], ["December 2026", "1", "3"],
            ["July 2026", "1", "6<sup>**</sup>"], ["January 2027", "2", "4"],
            ["ISM Supply Chain Planning Forecast", "December 16", "December 16"])).encode()
        self.assertEqual([r["beijing_at"] for r in cal.parse("ism", old, DAY)], [
            "2026-12-01T23:00:00+08:00", "2026-12-03T23:00:00+08:00",
            "2026-07-01T22:00:00+08:00", "2026-07-06T22:00:00+08:00"])
        with patch.object(probe, "get", return_value=(old + self.ism_january, "text/html")) as fetch:
            view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_ism")
        fetch.assert_called_once_with(self.ism_table)
        self.assertNotIn("ism_monthly_rechecks", view)
        self.assertEqual([r[1] for r in view["calendar"]], ["2027-01-05T23:00:00+08:00"])

    def test_ism_december_rollover_recovered_from_two_october_notices(self):
        self.at = "2026-12-26T07:41:16+08:00"
        pages = {
            self.ism_table: self.ism_january,
            self.ism_base + "pmi/october/": self.notice("Manufacturing", "November 2026", "Tuesday, December 1, 2026"),
            self.ism_base + "services/october/": self.notice("Services", "November 2026", "Thursday, December 3, 2026"),
        }
        with patch.object(probe, "get", side_effect=lambda url: (pages[url], "text/html")) as fetch:
            view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_ism")
        self.assertEqual([call.args[0] for call in fetch.call_args_list], list(pages))
        self.assertEqual(view["calendar_status"], {"intl_ism": "PROBE_OK"})
        self.assertEqual(view["calendar_errors"], {})
        self.assertFalse(view["calendar"])
        self.assertNotIn("calendar_rechecks", view)
        self.assertNotIn("ism_monthly_rechecks", view)

    def test_ism_unrecognized_then_404_recovers_both_years_and_holiday_dates(self):
        self.at = "2027-01-01T07:41:00+08:00"  # Still December in New York.
        pages = self.ism_reports()
        pages[self.ism_table] = b"<html>unrecognized</html>"

        def get(url):
            if url == self.ism_table.rstrip("/"):
                raise probe.HTTPError(url, 404, "not found", {}, None)
            return pages[url], "text/html"
        with patch.object(probe, "get", side_effect=get) as fetch:
            view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_ism")
        self.assertEqual(fetch.call_count, 6)
        self.assertEqual(view["calendar_status"], {"intl_ism": "PROBE_OK"})
        self.assertNotIn("calendar_rechecks", view)
        self.assertEqual([(r[0], r[1], r[4]) for r in view["calendar"]], [
            ("ISM Manufacturing PMI", "2027-01-05T23:00:00+08:00", self.ism_base + "pmi/november/"),
            ("ISM Services PMI", "2027-01-07T23:00:00+08:00", self.ism_base + "services/november/")])

    def test_ism_monthly_recheck_keeps_only_unverified_slots(self):
        self.at = "2026-12-30T19:40:00+08:00"
        page = self.ism_base + "services/october/"
        good = self.notice("Services", "November 2026", "Thursday, December 3, 2026")
        for bad in (good.replace(b"Services", b"Manufacturing"), good.replace(b"November", b"October"),
                    good.replace(b"2026", b"2025"), good.replace(b"Thursday", b"Monday"),
                    good.replace(b"10:00", b"11:00"), good.replace(b"December 3", b"December 32"),
                    good + good.replace(b"December 3", b"December 10"), b"<a href='https://invalid/'>More</a>"):
            with self.subTest(bad=bad):
                view = self.calendar_view({
                    self.ism_table: self.ism_january, page: bad,
                    self.ism_base + "pmi/october/": self.notice("Manufacturing", "November 2026",
                                                               "Tuesday, December 1, 2026"),
                }, "intl_ism")
                self.assertEqual(view["calendar_errors"], {"intl_ism": ["ISM_INCOMPLETE_2026_12"]})
                self.assertEqual(view["calendar_rechecks"], {"intl_ism": self.ism_table})
                self.assertEqual(view["ism_monthly_rechecks"], [["2026-12", "ISM Services PMI", page]])
                self.assertEqual([r[0] for r in view["calendar"]], ["ISM Manufacturing PMI"])

    def test_ism_monthly_window_includes_end_excludes_cutoff(self):
        pages = self.ism_reports()
        for at, expected in [
            ("2026-12-29T22:59:59+08:00", []),
            ("2026-12-29T23:00:00+08:00", ["ISM Manufacturing PMI"]),
            ("2027-01-05T23:00:00+08:00", ["ISM Services PMI"]),
            ("2027-01-07T23:00:00+08:00", []),
        ]:
            with self.subTest(at=at):
                self.at = at
                view = self.calendar_view(pages, "intl_ism")
                self.assertEqual([r[0] for r in view["calendar"]], expected)
                self.assertNotIn("calendar_rechecks", view)

    def test_ism_total_outage_handoff_and_single_cell_recovery(self):
        self.at = "2026-12-26T07:41:00+08:00"
        view = self.calendar_view({}, "intl_ism")
        self.assertEqual(view["calendar_status"]["intl_ism"], "PROBE_FAILED")
        self.assertEqual(view["ism_monthly_rechecks"], [
            [month, series, self.ism_base + path + "/" + issue + "/"]
            for month, issue in [("2026-12", "october"), ("2027-01", "november")]
            for series, path in [("ISM Manufacturing PMI", "pmi"), ("ISM Services PMI", "services")]])
        self.at = "2027-01-04T19:40:00+08:00"
        page = self.ism_base + "services/november/"
        pages = {self.ism_table: self.ism_january.replace(b"Thursday, Jan. 7", b""),
                 page: self.notice("Services", "December 2026", "Thursday, January 7, 2027")}
        view = self.calendar_view(pages, "intl_ism")
        self.assertEqual([r[4] for r in view["calendar"]], [self.ism_table, page])
        self.assertNotIn("ism_monthly_rechecks", view)
        self.assertNotIn("calendar_rechecks", view)

    def test_ism_issuer_archive_recovers_disconnected_site_across_new_year(self):
        self.at = "2027-01-01T07:41:00+08:00"
        index = []
        pages = {}
        for issue, period, days in [
            ("october", "November 2026", ("Tuesday, December 1, 2026", "Thursday, December 3, 2026")),
            ("november", "December 2026", ("Tuesday, January 5, 2027", "Thursday, January 7, 2027")),
        ]:
            for sector, day in zip(("manufacturing", "services"), days):
                path = f"/news-releases/{sector}-pmi-at-55-5-{issue}-2026-ism-{sector}-pmi-report-123.html"
                index.append(f'<a href="{path}">Report</a>')
                pages["https://www.prnewswire.com" + path] = (
                    self.notice(sector.title(), period, day) + b"<p>SOURCE Institute for Supply Management</p>")
        pages[cal.ISM_NEWSROOM] = "".join(index).encode()
        def get(url):
            if url == self.ism_table:
                return b"<html><script></script></html>", "text/html"
            if url == self.ism_table.rstrip("/"):
                raise probe.HTTPError(url, 404, "missing", {}, None)
            if url.startswith(self.ism_base):
                raise ConnectionResetError()
            return pages[url], "text/html"
        with patch.object(probe, "get", side_effect=get) as fetch:
            view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0] == "intl_ism")
        self.assertEqual([call.args[0] for call in fetch.call_args_list].count(cal.ISM_NEWSROOM), 1)
        self.assertEqual(view["calendar_status"], {"intl_ism": "PROBE_OK"})
        self.assertNotIn("calendar_rechecks", view)
        self.assertEqual([row[1] for row in view["calendar"]], ["2027-01-05T23:00:00+08:00", "2027-01-07T23:00:00+08:00"])
        self.assertEqual([row[4] for row in view["calendar"]], [url for url in pages if "november" in url])

    def test_ism_archive_rejects_untrusted_ambiguous_and_wrong_issue(self):
        self.at = "2027-01-04T19:40:00+08:00"
        path = "/news-releases/services-pmi-at-55-8-november-2026-ism-services-pmi-report-123.html"
        url = "https://www.prnewswire.com" + path
        link = f'<a href="{url}">Report</a>'
        body = self.notice("Services", "December 2026", "Thursday, January 7, 2027")
        issued = body + b"<p>SOURCE Institute for Supply Management</p>"
        for links, article in [
            (link.replace("www.prnewswire.com", "example.org"), issued),
            (link.replace("2026", "2025"), issued),
            (link + link.replace("123", "456"), issued),
            (link, body + b"<p>SOURCE Different publisher</p>"),
            (link, issued.replace(b"December 2026", b"December 2025")),
        ]:
            with self.subTest(links=links, article=article):
                view = self.calendar_view({
                    self.ism_table: self.ism_january.replace(b"Thursday, Jan. 7", b""),
                    cal.ISM_NEWSROOM: links.encode(), url: article,
                }, "intl_ism")
                self.assertEqual([row[0] for row in view["calendar"]], ["ISM Manufacturing PMI"])
                self.assertEqual(view["ism_monthly_rechecks"], [
                    ["2027-01", "ISM Services PMI", self.ism_base + "services/november/"]])

    def test_ism_cross_year_partial_keeps_confirmed_dates_and_rejects_conflicts(self):
        url = cal.SOURCES["ism"][2]
        self.at = "2026-12-30T19:40:00+08:00"
        def annual(year, *rows):
            return f"<h3>{year} ISM</h3>" + table(["Month", "Manufacturing PMI", "Services PMI"], *rows)
        dec = annual(2026, ["December", "Tuesday, Dec. 1", "Thursday, Dec. 3"])
        jan = ["January", "Tuesday, Jan. 5*", "Thursday, Jan. 7"]
        page = annual(2027, jan)
        limited = self.calendar_view({url: page.encode()}, "intl_ism")
        self.assertEqual(limited["calendar_errors"], {"intl_ism": ["ISM_INCOMPLETE_2026_12"]})
        self.assertEqual(limited["calendar_rechecks"], {"intl_ism": url})
        self.assertEqual([r[0] for r in limited["calendar"]], ["ISM Manufacturing PMI"])
        full = self.calendar_view({url: (dec + page).encode()}, "intl_ism")
        self.assertEqual(full["calendar"], limited["calendar"])
        self.assertNotIn("calendar_rechecks", full)
        self.at = "2027-01-04T19:40:00+08:00"
        conflict = annual(2027, jan, ["January", "Monday, Jan. 4", "Thursday, Jan. 7"])
        view = self.calendar_view({url: conflict.encode()}, "intl_ism")
        self.assertEqual(view["calendar_rechecks"], {"intl_ism": url})
        self.assertEqual([r[0] for r in view["calendar"]], ["ISM Services PMI"])

    def test_ism_missing_month_or_cell_cannot_hide_behind_later_month(self):
        url = cal.SOURCES["ism"][2]
        def page(*rows):
            return ("<h3>2027 ISM PMI Reports Release Dates</h3>" + table(
                ["Month", "Manufacturing PMI", "Services PMI"], *rows,
                ["March", "Monday, Mar. 1", "Wednesday, Mar. 3"])).encode()
        jan = ["January", "Tuesday, Jan. 5*", "Thursday, Jan. 7"]
        for at, rows in (("2026-12-30T19:40:00+08:00", []), ("2027-01-04T19:40:00+08:00", []),
                         ("2027-01-30T19:40:00+08:00", [jan])):
            self.at = at
            view = self.calendar_view({url: page(*rows)}, "intl_ism")
            self.assertEqual(view["calendar_status"], {"intl_ism": "COVERAGE_LIMITED"})
            self.assertEqual(view["calendar_rechecks"], {"intl_ism": url})
            self.assertFalse(view["calendar"])
        self.at = "2027-01-04T19:40:00+08:00"
        for short in (jan[:2] + [""], jan[:2] + ["Wednesday, Jan. 7"]):
            view = self.calendar_view({url: page(short)}, "intl_ism")
            self.assertEqual(view["calendar_rechecks"], {"intl_ism": url})
            self.assertEqual([r[0] for r in view["calendar"]], ["ISM Manufacturing PMI"])
        self.at = "2027-01-16T19:40:00+08:00"
        view = self.calendar_view({url: page(jan)}, "intl_ism")
        self.assertFalse(view["calendar"])
        self.assertNotIn("calendar_rechecks", view)

    def test_recheck_urls_replay_official_releases_or_confirm_empty(self):
        self.at = "2027-01-04T19:40:00+08:00"
        keys = ("bls_", "intl_ism")
        links = self.calendar_view({}, *keys)["calendar_rechecks"]
        pages = {
            links["bls_2027_01"]: ("Schedule of Selected Releases for January 2027" + table(
                *self.january,
                ["Friday, January 08, 2027", "08:30 AM", "Real Earnings"])).encode(),
            links["intl_ism"]: ("<h3>2027 ISM PMI Reports Release Dates</h3>" + table(
                ["Month", "Manufacturing PMI", "Services PMI"],
                ["January", "Tuesday, Jan. 5*", "Thursday, Jan. 7"])).encode(),
        }
        view = self.calendar_view(pages, *keys)
        self.assertEqual([row[:2] for row in view["calendar"]], [
            ["ISM Manufacturing PMI", "2027-01-05T23:00:00+08:00"],
            ["JOLTS", "2027-01-05T23:00:00+08:00"],
            ["ISM Services PMI", "2027-01-07T23:00:00+08:00"],
            ["Employment Situation", "2027-01-08T21:30:00+08:00"]])
        self.assertNotIn("calendar_rechecks", view)
        self.at = "2027-01-16T19:40:00+08:00"
        view = self.calendar_view(pages, *keys)
        self.assertFalse(view["calendar"])
        self.assertNotIn("calendar_rechecks", view)

    def test_shared_requests_are_per_run_and_retry_across_concurrent_periods(self):
        def fail(url):
            raise TimeoutError()
        with patch.object(probe, "get", side_effect=fail) as fetch, patch.object(probe.time, "sleep"):
            for run in (1, 2):
                jobs = [j for j in probe.schedule_jobs(stamp(self.at))
                        if j[0].startswith(("bls_", "fed_meeting_", "nbs_annual_"))]
                with ThreadPoolExecutor(max_workers=6) as pool:
                    results = list(pool.map(lambda j: probe.run_one(*j), jobs))
                self.assertEqual(len(results), 6)
                self.assertTrue(all(r["attempts"] == 2 and r["status"] == "PROBE_FAILED" for r in results))
                for url in (probe.BLS_ICAL, probe.FED_CAL, probe.NBS, probe.NBS_INDEX):
                    self.assertEqual(sum(c.args == (url,) for c in fetch.call_args_list), 2 * run, url)

    def test_shared_page_retry_can_recover_both_years(self):
        fed = " ".join(f"{year} FOMC Meetings January 1-2 March 5-6 April 12-13 June 1-2 "
                       "July 7-8 September 1-2 October 3-4 December 30-31" for year in (2026, 2027))
        with patch.object(probe, "get", side_effect=[TimeoutError(), (fed.encode(), "text/html")]) as fetch:
            view = self.handoff(j for j in probe.schedule_jobs(stamp(self.at)) if j[0].startswith("fed_meeting_"))
        self.assertEqual(fetch.call_count, 2)
        self.assertFalse(view["calendar_errors"])
        self.assertEqual(len(view["calendar"]), 2)

    def test_all_sources_local_periods(self):
        def names(at):
            return {n for n, _, _ in probe.schedule_jobs(stamp(at))}
        base = {"intl_" + key for key in cal.SOURCES} | {
            "nbs_annual_schedule", "customs_annual_schedule", "fed_meeting_calendar", "bls_2026_12"}
        self.assertEqual(len(base), 10)
        self.assertTrue({"intl_itu", "intl_un", "intl_eurostat", "intl_ons", "intl_census_trade",
                         "intl_census_m3"}.isdisjoint(names(self.at)))
        self.assertEqual(names("2026-12-24T19:40:00+08:00"), base)
        self.assertEqual(names(self.at), base | {
            "nbs_annual_schedule_2027", "customs_annual_schedule_2027", "fed_meeting_calendar_2027",
            "intl_bea_2027", "bls_2027_01"})
        self.assertEqual(names("2026-12-25T07:40:00+08:00") - base,
                         {"nbs_annual_schedule_2027", "customs_annual_schedule_2027"})
        for at in ("2026-02-25T19:40:00+08:00", "2028-02-29T19:40:00+08:00"):
            self.assertEqual([n for n, _, _ in probe.bls_jobs(stamp(at))],
                             [f"bls_{at[:4]}_02", f"bls_{at[:4]}_03"])

    def test_bls_primary_recovery_and_stale_mirror(self):
        def page(modified):
            html = ("Schedule of Selected Releases for December 2026" +
                    table(*self.december[:3], ["Friday, December 25, 2026", "", "Holiday"],
                          ["Wednesday, December 30, 2026", "10:00 AM", "Consumer Price Index"]) +
                    "Last Modified Date: " + modified)
            return html.encode(), "text/html"
        fresh = page("December 07, 2026")
        stale = page("September 29, 2025")
        def fetch(url):
            if "/2027/" in url or url == probe.BLS_ICAL:
                raise probe.HTTPError(url, 404, "private response", {}, None)
            return fresh
        with patch.object(probe, "get", side_effect=fetch):
            view = self.handoff(probe.bls_jobs(stamp(self.at)))
        row, = view["calendar"]
        self.assertEqual(row[0:2], ["Consumer Price Index", "2026-12-30T23:00:00+08:00"])
        self.assertTrue(row[4].startswith(probe.BLS_PRIMARY + "/"))
        self.assertEqual(view["calendar_rechecks"], {
            "bls_2027_01": "https://www.bls.gov/schedule/2027/01_sched_list.htm"})
        self.assertEqual(view["calendar_errors"], {"bls_2027_01": ["primary:HTTP_404", "ical:HTTP_404", "mirror:HTTP_404"]})
        with patch.object(probe, "get", side_effect=[TimeoutError(), TimeoutError(), fresh]):
            view = self.handoff([next(probe.bls_jobs(stamp(self.at)))])
        self.assertTrue(view["calendar"][0][4].startswith(probe.BLS_MIRROR + "/"))
        self.assertNotIn("calendar_rechecks", view)
        self.assertFalse(view["calendar_errors"])
        with patch.object(probe, "get", side_effect=[TimeoutError(), TimeoutError(), stale] * 2):
            view = self.handoff([next(probe.bls_jobs(stamp(self.at)))])
        self.assertFalse(view["calendar"])
        self.assertIn("mirror:BLS_STALE_SCHEDULE", view["calendar_errors"]["bls_2026_12"])


    def test_official_ical_fallback(self):
        raw = (b"BEGIN:VCALENDAR\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20261201T150000Z\r\nSUMMARY:JOLTS\r\nEND:VEVENT\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20261204T133000Z\r\nSUMMARY:Employment Situation\r\nEND:VEVENT\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20261215T133000Z\r\nSUMMARY:PPI\r\nEND:VEVENT\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20270105T150000Z\r\nSUMMARY:JOLTS\r\nEND:VEVENT\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20270113T133000Z\r\nSUMMARY:CPI\r\nEND:VEVENT\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20270114T133000Z\r\nSUMMARY:PPI\r\nEND:VEVENT\r\n"
               b"BEGIN:VEVENT\r\nDTSTART:20261230T150000Z\r\nSUMMARY:Consumer Price In\r\n"
               b" dex\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nDTSTART;TZID=America/New_York:20270101T050000\r\n"
               b"SUMMARY:Employment Situation\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nDTSTART:20261231T160000Z\r\nSTATUS:CANCELLED\r\n"
               b"SUMMARY:Producer Price Index\r\nEND:VEVENT\r\nEND:VCALENDAR")
        with patch.object(probe, "get", side_effect=[TimeoutError(), (raw, "text/calendar"), TimeoutError()]) as fetch:
            view = self.handoff(probe.bls_jobs(stamp(self.at)))
        self.assertEqual(fetch.call_count, 3)
        self.assertFalse(view["calendar_errors"])
        self.assertEqual([(r[0], r[1], r[4]) for r in view["calendar"]],
                         [("Consumer Price Index", "2026-12-30T23:00:00+08:00", probe.BLS_ICAL),
                          ("Employment Situation", "2027-01-01T18:00:00+08:00", probe.BLS_ICAL)])

    def test_fed_annual_sections_and_cross_year_ranges(self):
        fed = " ".join(f"{year} FOMC Meetings January 1-2 March 5-6* Apr/May 30-1 June 1-2 "
                       "July 7-8 September 1-2 October 3-4 December 30-31" for year in (2026, 2027))
        jobs = [j for j in probe.schedule_jobs(stamp(self.at)) if j[0].startswith("fed_meeting_")]
        with patch.object(probe, "get", return_value=(fed.encode(), "text/html")) as fetch:
            view = self.handoff(jobs)
        fetch.assert_called_once_with(probe.FED_CAL)
        self.assertEqual(len(view["calendar_status"]), 2)
        self.assertFalse(view["calendar_errors"])
        dates = [(row[0], row[6]["local_start_date"], row[6]["local_end_date"]) for row in view["calendar"]]
        self.assertCountEqual(dates, [("FOMC meeting", "2026-12-30", "2026-12-31"),
                                      ("FOMC meeting", "2027-01-01", "2027-01-02")])
        with patch.object(probe, "get", return_value=(fed.partition("2027 FOMC")[0].encode(), "text/html")):
            view = self.handoff(jobs)
        self.assertEqual(view["calendar_errors"], {"fed_meeting_calendar_2027": ["FED_YEAR_NOT_LISTED"]})
        self.assertEqual(len(view["calendar"]), 1)

    def test_nbs_shared_march_pmi_time_requires_official_note(self):
        def fixture(year, march, note, title="采购经理指数月度报告", month=3, clock="9:30"):
            dates = ["……"] * 12
            clocks = ["……"] * 12
            dates[month - 1] = march
            clocks[month - 1] = clock
            rows = [["序号", "内容"] + [f"{m}月" for m in range(1, 13)],
                    ["4", title] + dates, ["4", title] + clocks,
                    ["9", "工业经济效益月度报告"] + ["……"] * 12]
            rows += [[str(i), f"非核心指标{i}"] + ["……"] * 12 for i in range(10, 18)]
            return (f"<h1>{year}年国家统计局主要统计信息发布日程表</h1>"
                    + table(*rows) + f"<p>{note}</p>").encode()

        for year, march, note, days in (
            (2026, "4/三注531/二", "5.因春节假期影响，2月份采购经理指数月度报告于3月4日发布。", (4, 31)),
            (2027, "1/一注531/三", "5.3月1日发布2月份采购经理指数月度报告。", (1, 31)),
        ):
            with self.subTest(year=year):
                events = probe.parse_nbs_calendar(fixture(year, march, note), year)["events"]
                self.assertEqual([e["beijing_at"] for e in events],
                                 [f"{year}-03-{d:02d}T09:30:00+08:00" for d in days])
                self.assertTrue(all("采购经理指数" in e["title"] for e in events))

        note = "5.3月1日发布2月份采购经理指数月度报告。"
        # Read the referenced note and clock from the table even if renumbered or rescheduled.
        moved = fixture(2027, "1/一注6<br>31/三", "6." + note[2:], clock="10：00")
        self.assertEqual([e["beijing_at"] for e in probe.parse_nbs_calendar(moved, 2027)["events"]],
                         ["2027-03-01T10:00:00+08:00", "2027-03-31T10:00:00+08:00"])
        for raw in (
            fixture(2027, "1/一31/三", note),
            fixture(2027, "1/一注531/三", ""),
            fixture(2027, "1/一注531/三", "1" + note),  # Note 15 is not note 5.
            fixture(2027, "1/一注531/三", note, clock="……"),
            fixture(2027, "1/一注531/三", note.replace("3月1日", "3月2日")),
            fixture(2027, "1/一注531/三", note, title="居民消费价格指数月度报告"),
            fixture(2027, "1/一注531/三", note, month=4),
        ):
            with self.assertRaisesRegex(ValueError, "NBS_DAY_TIME_PAIR_MISMATCH"):
                probe.parse_nbs_calendar(raw, 2027)
        with self.assertRaisesRegex(ValueError, "NBS_WEEKDAY_MISMATCH"):
            probe.parse_nbs_calendar(fixture(2027, "1/二注531/三", note), 2027)

    def test_nbs_index_and_unlisted_year(self):
        def parse(raw, year):
            if raw != str(year).encode():
                raise ValueError("NBS_YEAR_IDENTITY")
            return {"year": year, "events": [{"title": str(year), "beijing_at": f"{year}-01-01T09:00:00+08:00"}],
                    "source_url": probe.NBS}
        index = '<a href="./2027/edition.html">2027年国家统计局主要统计信息发布日程表</a>'
        def fetch(url):
            if url == probe.NBS_INDEX:
                return index.encode(), "text/html"
            return (b"2026" if url == probe.NBS else b"2027"), "text/html"
        with patch.object(probe, "get", side_effect=fetch), patch.object(probe, "parse_nbs_calendar", side_effect=parse):
            jobs = [j for j in probe.schedule_jobs(stamp(self.at)) if j[0].startswith("nbs_annual")]
            view = self.handoff(jobs)
            row, = view["calendar"]
            self.assertEqual(row[4], probe.NBS_INDEX + "2027/edition.html")
            self.assertEqual(view["calendar_errors"], {})
            index = index.replace("2027", "2026")
            missing = self.handoff(jobs)
        self.assertEqual(missing["calendar_status"]["nbs_annual_schedule_2027"], "COVERAGE_LIMITED")
        self.assertEqual(missing["calendar_errors"], {"nbs_annual_schedule_2027": ["NBS_YEAR_NOT_LISTED"]})

    def test_complete_bls_month_outside_window_needs_no_recheck(self):
        html = ("Schedule of Selected Releases for December 2026" +
                table(*self.december, ["Wednesday, December 30, 2026", "10:00 AM", "Metropolitan Area Employment and Unemployment"],
                      ["Tuesday, December 29, 2026", "10:00 AM", "State Employment and Unemployment"]))
        with patch.object(probe, "get", return_value=(html.encode(), "text/html")) as fetch:
            self.assertEqual(len(probe.bls_month(probe.BLS_PRIMARY, 2026, 12, DAY)["events"]), 4)
            view = self.handoff([next(probe.bls_jobs(stamp(self.at)))])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(view["calendar_status"], {"bls_2026_12": "PROBE_OK"})
        self.assertFalse(view["calendar"])
        self.assertFalse(view["calendar_errors"])
        self.assertNotIn("calendar_rechecks", view)

    def test_rolling_tables_across_year_and_month(self):
        self.at = "2026-12-29T19:40:00+08:00"
        pages = {
            "census_retail": "Advance Monthly Retail Trade Report" + table(["December 2026", "January 4, 2027"]),
            "ecb": "04/01/2027 Governing Council monetary policy meeting",
            "boj": "<h2>2027</h2>" + table(["Date of MPM", "Minutes"], ["Jan. 4 (Mon.), 5 (Tue.)", "-"]),
            "boe": "2027 confirmed dates Monday 4 January January MPC Summary and minutes",
        }
        def get(url):
            key = next(k for k, (_, _, u) in cal.SOURCES.items() if u == url)
            return pages[key].encode(), "text/html"
        jobs = [j for j in cal.jobs(stamp(self.at).date(), get, as_of=stamp(self.at)) if j[0][5:] in pages]
        view = self.handoff(jobs)
        self.assertFalse(view["calendar_errors"])
        self.assertEqual(len(view["calendar"]), 4)
        pages["boj"] = pages["boj"].replace("2027", "2025")
        pages["census_retail"] = table(["November 2026", "December 30, 2026"])
        view = self.handoff(jobs)
        self.assertEqual(view["calendar_errors"], {"intl_boj": ["CALENDAR_OUTDATED"],
                                                   "intl_census_retail": ["CALENDAR_NEXT_YEAR_NOT_LISTED"]})
        self.assertTrue(any(r[0].startswith("Advance retail") for r in view["calendar"]))
        self.assertFalse(any(r[0].startswith("Bank of Japan") for r in view["calendar"]))

    def test_month_change_window_edges_and_partial_diagnostics(self):
        self.at = "2026-05-29T19:40:00+08:00"
        def release(at):
            return dict(title=at, beijing_at=at, source_url="fixture", region="EU",
                        schedule_kind="official_calendar")
        instants = ["2026-05-29T19:40:00+08:00", "2026-05-29T19:40:01+08:00",
                    "2026-06-05T19:40:00+08:00", "2026-06-05T19:40:01+08:00"]
        view = self.handoff([("intl_ecb", lambda: {"events": list(map(release, instants))}, "fixture")])
        self.assertEqual([row[1] for row in view["calendar"]], instants[1:3])
        html = table(["April 2026", "May 30, 2026"]).encode()
        job = next(j for j in cal.jobs(stamp(self.at).date(), lambda url: (html, "text/html"),
                                       as_of=stamp(self.at)) if j[0] == "intl_census_retail")
        view = self.handoff([job])
        self.assertEqual(view["calendar_errors"], {"intl_census_retail": ["CALENDAR_NEXT_MONTH_NOT_LISTED"]})
        self.assertEqual(len(view["calendar"]), 1)

    def test_undated_mirror_and_wrong_period_cannot_mask_gap(self):
        page = ("Schedule of Selected Releases for December 2026" +
                table(["Wednesday, December 30, 2026", "10:00 AM", "Consumer Price Index"]))
        responses = [(page.replace("December", "November").encode(), "text/html"),
                     TimeoutError(), (page.encode(), "text/html")]
        with patch.object(probe, "get", side_effect=responses * 2):
            view = self.handoff([next(probe.bls_jobs(stamp(self.at)))])
        self.assertEqual(view["calendar"], [])
        self.assertEqual(view["calendar_errors"]["bls_2026_12"],
                         ["primary:BLS_MONTH_IDENTITY", "ical:TimeoutError", "mirror:BLS_MIRROR_UNDATED"])
        self.assertEqual(list(view["calendar_rechecks"]), ["bls_2026_12"])

    def test_ism_recheck_only_on_failure_and_holiday_dates(self):
        def fail():
            raise probe.HTTPError("https://example.org/unused", 404, "not found", {}, None)
        url = cal.SOURCES["ism"][2]
        view = self.handoff([("intl_ism", fail, "fixture"), ("intl_bea", fail, "fixture")])
        self.assertEqual(view["calendar_rechecks"], {"intl_ism": url})
        self.at = "2027-01-01T19:40:00+08:00"
        html = "<h3>2027 ISM PMI Reports Release Dates</h3>" + table(
            ["Month", "Manufacturing PMI", "Services PMI"], ["January", "Tuesday, Jan. 5*", "Thursday, Jan. 7"],
            ["February", "Monday, Feb. 1", "Wednesday, Feb. 3"])
        job = next(j for j in cal.jobs(stamp(self.at).date(), lambda u: (html.encode(), "text/html"),
                                       as_of=stamp(self.at)) if j[0] == "intl_ism")
        view = self.handoff([job])
        self.assertNotIn("calendar_rechecks", view)
        self.assertEqual([r[1] for r in view["calendar"]], ["2027-01-05T23:00:00+08:00", "2027-01-07T23:00:00+08:00"])

    def test_scope_is_series_specific(self):
        for title in ("Consumer Price Index for December", "Producer Price Index for October",
                      "The Employment Situation for July", "Job Openings and Labor Turnover Survey"):
            self.assertTrue(cal.BLS_CORE.match(title), title)
        for title in ("Metropolitan Area Employment and Unemployment", "State Employment and Unemployment",
                      "Real Earnings", "Employment Cost Index", "U.S. Import and Export Price Indexes"):
            self.assertFalse(cal.BLS_CORE.match(title), title)
        for title in ("采购经理指数月度报告", "工业经济效益月度报告", "工业生产者价格指数月度报告",
                      "居民消费价格指数月度报告", "国民经济运行情况"):
            self.assertTrue(title.startswith(cal.NBS_CORE))
        for title in ("能源生产情况月度报告", "规模以上文化及相关产业生产经营季度报告", "全国居民收支情况季度报告"):
            self.assertFalse(title.startswith(cal.NBS_CORE))

    def test_local_dates_and_bounded_errors(self):
        # US spring-forward makes a local midnight fall within the 168-hour window.
        self.assertEqual(cal.local_dates(stamp("2027-03-07T23:30:00-05:00"), cal.NY)[1], dt.date(2027, 3, 15))
        self.assertEqual(cal.local_dates(stamp("2026-10-25T00:15:00-04:00"), cal.NY)[1], dt.date(2026, 11, 1))
        def fail():
            raise ValueError("private response text: https://example.org")
        jobs = [(name, fail, "fixture") for name, _, _ in probe.schedule_jobs(stamp(self.at))]
        view = self.handoff(jobs)
        self.assertEqual(set(view["calendar_errors"]), set(view["calendar_status"]))
        self.assertEqual(set(view["calendar_status"].values()), {"PARSE_FAILED"})
        self.assertNotIn("private", json.dumps(view))
        self.assertEqual(cal.calendar_error(ValueError("NBS_DAY_TIME_PAIR_MISMATCH:private")), "NBS_DAY_TIME_PAIR_MISMATCH")


class MarketSources(unittest.TestCase):
    def snapshot(self, items, expected=None):
        rows = [dict(name=name, data=data, source="fixture", status="PROBE_OK",
                     started_at=CUT, finished_at=CUT) for name, data in items]
        return normalize(dict(schema_version=3, started_at=CUT, finished_at=CUT, results=rows),
                         stamp(CUT), expected)

    def test_copper_keeps_source_date_and_own_prior(self):
        def series(url, *points):
            return dict(market_id="copper", provider_symbol="LME_CU_3M", provider_name="LME Copper 3-month",
                        instrument_type="LME_3M", provider_currency="USD", expected_unit="USD/metric tonne",
                        provider_timezone="Europe/London", source_url=url, time_precision="date",
                        quote_type="westmetall_lme_three_month_daily_reference",
                        bars=[dict(provider_local_date=f"2026-12-{day}",close=p) for day,p in points])
        base = probe.PUBLIC_COMMODITIES["copper"][0]
        annual = probe.copper_year_url(stamp(CUT))
        old = ("public_copper", series(base, (16,90), (17,100)))
        new = ("annual_copper", series(annual, (17,100), (18,103)))
        quote = build(self.snapshot([old, new]))["markets"]["copper"]
        self.assertEqual((quote["source_url"], quote["trade_date"]), (annual,"2026-12-18"))
        self.assertAlmostEqual(quote["change_pct"], 3)
        self.assertEqual(build(self.snapshot([old]))["markets"]["copper"]["price"], 100)
        conflict = ("public_copper", series(base, (18,102)))
        self.assertNotIn("copper", build(self.snapshot([conflict, new]))["markets"])

    def test_metalsmarket_ask_fallback_and_conflict(self):
        raw = table(["LME 3 MONTH SETTLEMENTS"], ["3 MON", "USD", "18/12/2026"],
                    ["METAL", "BID", "ASK"], ["COPPER", "11918.00", "11920.00"]).encode()
        data = probe.parse_metalsmarket(raw, stamp(CUT))
        backup = ("metalsmarket_copper", data)
        series = dict(data, source_url=probe.PUBLIC_COMMODITIES["copper"][0],
                      quote_type="westmetall_lme_three_month_daily_reference",
                      bars=[dict(provider_local_date="2026-12-17", close=11962)])
        primary = ("public_copper", series)
        for items in ([backup], [primary, backup]):
            out = build(self.snapshot(items))
            q = out["markets"]["copper"]
            self.assertEqual((q["price"], q["source_url"], q["change_pct"]), (11920, probe.METALSMARKET_URL, None))
            self.assertEqual(q["quote_type"], probe.METALSMARKET_QUOTE)
        series["bars"].append(dict(provider_local_date="2026-12-18", close=11920))
        q = build(self.snapshot([primary, backup]))["markets"]["copper"]
        self.assertAlmostEqual(q["change_pct"], (11920/11962-1)*100)
        series["bars"][-1]["close"] += 1
        self.assertNotIn("copper", build(self.snapshot([primary, backup]))["markets"])
        for token, other in [(b"USD", b"EUR"), (b"3 MON", b"CASH"), (b"ASK", b"LAST"),
                             (b"COPPER", b"ZINC"), (b"18/12", b"21/12"), (b"11918", b"11921")]:
            with self.assertRaises(ValueError):
                probe.parse_metalsmarket(raw.replace(token, other), stamp(CUT))

    def test_lme_delayed_publication_and_holidays(self):
        for cutoff, due in [
            ("2026-12-21T07:40:00+08:00", "2026-12-17"),
            ("2026-12-21T19:40:00+08:00", "2026-12-18"),
            ("2026-12-25T07:40:00+08:00", "2026-12-23"),
            ("2026-12-28T19:40:00+08:00", "2026-12-23"),
            ("2026-12-29T11:29:59+00:00", "2026-12-23"),
            ("2026-12-29T11:30:00+00:00", "2026-12-24"),
            ("2027-01-04T19:40:00+08:00", "2026-12-31"),
            ("2027-07-06T10:30:00+00:00", "2027-07-05"),
        ]:
            self.assertEqual(copper_expected_date(stamp(cutoff)), due, cutoff)
        quote = probe.copper_series(probe.METALSMARKET_URL, probe.METALSMARKET_QUOTE, {dt.date(2026,12,23):11911})
        for day, overdue in [(25, False), (28, False), (29, True)]:
            at = f"2026-12-{day}T19:40:00+08:00"
            row = dict(name="metalsmarket_copper", data=quote, source=probe.METALSMARKET_URL,
                       status="PROBE_OK", started_at=at, finished_at=at)
            out = build(normalize(dict(schema_version=3, started_at=at, finished_at=at, results=[row]), stamp(at)))
            self.assertEqual(out["markets"]["copper"]["trade_date"], "2026-12-23")
            self.assertEqual(["copper", "COPPER_REFERENCE_OVERDUE"] in out["research_view"]["market_gaps"], overdue)

    def test_asia_fallback_stale_primary_and_date_gap(self):
        for key, code in probe.NAVER_INDEX.items():
            chart = dict(reutersCode=code, priceInfos=[
                dict(localDate="20261217",closePrice=100),dict(localDate="20261218",closePrice=102)])
            data = probe.parse_naver_index(json.dumps(chart), key, stamp(CUT))
            stale = dict(data, provider_symbol=probe.YAHOO[key][0], bars=data["bars"][:1])
            items = [("yahoo_"+key,stale), ("naver_"+key,data)]
            snap = self.snapshot(items, {key:"2026-12-18"})
            snap["market_sessions"] = {key:dict(expected_trade_date="2026-12-18",prior_trade_date="2026-12-17")}
            quote = build(snap)["markets"][key]
            self.assertAlmostEqual(quote["change_pct"], 2)
            self.assertEqual(quote["source_url"], probe.naver_url(key))
            gap = next(g for g in build(self.snapshot(items, {key:"2026-12-16"}))["gaps"] if g["key"]==key)
            self.assertEqual(gap["attempts"][0]["dates"], ["2026-12-17"])
            with self.assertRaises(ValueError):
                probe.parse_naver_index(json.dumps(dict(chart,reutersCode="other")), key, stamp(CUT))


class FeedHandoff(unittest.TestCase):
    def test_only_news_reaches_the_research_view(self):
        raw = b"""<rss><channel><item><title>post</title><link>https://example.org</link>
            <pubDate>Sat, 19 Dec 2026 23:00:00 GMT</pubDate>
            <comments>https://news.ycombinator.com/item?id=1</comments></item></channel></rss>"""
        entries = [dict(name=name, status="PROBE_OK", source="fixture", started_at=CUT,
                        finished_at=CUT, data=parse_rss_candidates(raw, HN_RSS))
                   for name in ("hacker_news_rss", "hot_aggregate", "baidu_hot_fallback")]
        snap = normalize(dict(schema_version=3, results=entries, started_at=CUT, finished_at=CUT), stamp(CUT))
        out = build(snap)
        view = out["research_view"]
        self.assertFalse({"hot_aggregate", "baidu_hot_fallback"} & {r[0] for r in view["source_status"]})
        self.assertFalse({"domestic_topic_candidates", "discussion"} & out.keys())
        self.assertFalse({"hot", "hot_counts", "discussion"} & view.keys())
        self.assertEqual(set(view["batch_manifest"]), {"feed"})
        self.assertNotIn("discussion_reserve", out["research_budget"])
        article, = out["current_window_feed_candidates"]
        self.assertEqual(article["url"], "https://example.org")
        self.assertNotIn("discussion_url", article)
        self.assertEqual(references(out, ["F1"])["F1"][1], article["url"])
        with self.assertRaisesRegex(ValueError, "INVALID_REFERENCE_ID"):
            references(out, ["H1"])


if __name__ == "__main__":
    unittest.main()
