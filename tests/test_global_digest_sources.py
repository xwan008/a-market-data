"""Offline end-to-end tests for official calendars and discussion handoff."""
import datetime as dt
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import global_digest_calendars as cal
import global_digest_discussions as disc
import global_digest_source_probe as probe
from global_digest_model_handoff import build
from global_digest_research_budget import attach_view, compact_json
from global_digest_snapshot_research import normalize, stamp
from global_digest_source_probe import HN_RSS, parse_aggregate, parse_rss_candidates

CUT = "2026-12-19T23:41:00+00:00"
DAY = dt.date(2026, 12, 20)


def table(*rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row)
                              + "</tr>" for row in rows) + "</table>"


class Calendars(unittest.TestCase):
    @patch("global_digest_source_probe.time.sleep")
    def test_itu_retry_and_calendar_error_handoff(self, sleep):
        valid = table(["2026-12-22", "2026-12-22", "ITU", "Forum", "Standards", "", "Confirmed"])
        def collect(second):
            responses = iter([b"<html>unrecognized</html>", second])
            job = next(j for j in cal.jobs(DAY, lambda url: (next(responses), "text/html"))
                       if j[0] == "intl_itu")
            return probe.run_one(*job)
        ok = collect(valid.encode())
        self.assertEqual(ok["attempts"], 2)
        self.assertEqual(len(ok["data"]["events"]), 1)
        itu = collect(b"<html>unrecognized</html>")
        un = dict(name="intl_un", source="fixture", status="PROBE_FAILED", errors=["HTTP_503"]*2)
        rows = [dict(row, started_at=CUT, finished_at=CUT) for row in (itu, un)]
        out = build(normalize(dict(schema_version=3, results=rows, started_at=CUT, finished_at=CUT), stamp(CUT)))
        self.assertEqual(out["calendar_errors"], {"intl_un":["HTTP_503"]*2, "intl_itu":["UNRECOGNIZED_CALENDAR"]})
        self.assertEqual(out["research_view"]["calendar_status"],
                         {"intl_un":"PROBE_FAILED", "intl_itu":"PARSE_FAILED"})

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
            "bea": table(["Year 2026", "Release"], ["December 23 8:30 AM", "News", "GDP"]),
            "census_retail": "Advance Monthly Retail Trade Report" + table(["November 2026", "December 23, 2026"]),
            "census_m3": table(["November 2026", "12/23/2026", "TBD"]),
            "census_trade": table(["November 2026", "December 23, 2026", "WED"]),
            "eurostat": "BEGIN:VEVENT\nDTSTART:20261223T100000Z\nSUMMARY:Inflation\nEND:VEVENT",
            "ecb": "<div>23/12/2026 Governing Council: monetary policy meeting (Day 2), followed by press conference</div>",
            "boe": "2026 confirmed dates Thursday 24 December December MPC Summary and minutes",
            "boj": table(["Dec. 21", "8:50", "Statistics"], ["23", "8:50", "Minutes"], ["", "around 14:00", "Report"]),
            "ons": "<li><a>GDP</a><p>Release date: 22 December 2026 7:00am | Confirmed</p></li>",
            "un": "Meetings to be held at UNOG in 2026" + table(["Conference", "21-Dec", "23 December"], ["Forum", "28 Sept.", "2-Oct"], ["Meeting", "9 November"]),
            "itu": table(["1", "", "2026-12-22", "2026-12-22", "ITU", "Forum", "Standards", "", "Confirmed"])
        }
        self.assertEqual(set(cal.SOURCES), set(samples))
        rows = {k: cal.parse(k, html.encode(), DAY) for k, html in samples.items()}
        self.assertEqual(rows["bea"][0]["beijing_at"], "2026-12-23T21:30:00+08:00")
        self.assertEqual(rows["boj"][1]["beijing_at"], "2026-12-23T07:50:00+08:00")
        self.assertEqual(rows["ons"][0]["beijing_at"], "2026-12-22T15:00:00+08:00")
        self.assertNotIn("beijing_at", rows["boj"][2])
        self.assertEqual(rows["eurostat"][0]["beijing_at"], "2026-12-23T18:00:00+08:00")
        self.assertEqual(rows["un"][0]["local_end_date"], "2026-12-23")
        self.assertEqual(rows["itu"][0]["local_start_date"], "2026-12-22")

    def test_cross_year_dst_and_failure_isolation(self):
        html = table(["Dec. 23", "8:50", "Release"], ["Jan. 4", "8:50", "Next"])
        events = cal.parse("boj", html.encode(), DAY)
        self.assertTrue(events[1]["beijing_at"].startswith("2027-01-04"))
        self.assertEqual(cal.event("bea", "GDP", dt.date(2026, 7, 1), dt.time(8, 30))["beijing_at"],
                         "2026-07-01T20:30:00+08:00")
        bad = next(iter(cal.jobs(DAY, lambda url: (b"<html>blocked</html>", "text/html"))))[1]()
        results = [dict(name=name, status="PROBE_OK", data=data, source="fixture", started_at=CUT, finished_at=CUT)
                   for name, data in [("intl_boj", {"events": events}), ("intl_bea", bad)]]
        snap = normalize(dict(schema_version=3, started_at=CUT, finished_at=CUT, results=results), stamp(CUT))
        view = build(snap)["research_view"]
        self.assertEqual(view["calendar_status"]["intl_bea"], "PARSE_FAILED")
        self.assertEqual([r[0] for r in view["calendar"]], ["Release"])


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


class Discussions(unittest.TestCase):
    def setUp(self):
        doc = b'<a href="https://example.com/list">ignore</a><a href="https://www.zhihu.com/question/123">real question</a>'
        self.hot = parse_aggregate(doc)
        self.assertEqual(self.hot["counts"], {"zhihu": 1})
        raw = b"""<rss><channel><item><title>post</title><link>https://example.org</link>
            <comments>https://news.ycombinator.com/item?id=1</comments></item></channel></rss>"""
        article = parse_rss_candidates(raw, HN_RSS)["items"][0]
        self.d = build({"cutoff_at": CUT, "probe_started_at": CUT, "market_candidates": {},
                        "domestic_hotlist_candidates": dict(self.hot, observed_by_cutoff=True, observed_at=CUT, source="fixture"),
                        "rss_candidates": [dict(article, source_id="hacker_news_rss", within_window_candidate=True)]})

    @patch.dict(os.environ, {}, clear=True)
    def test_hn_keeps_article_without_comment_requests(self):
        article, = self.d["current_window_feed_candidates"]
        self.assertEqual(article["url"], "https://example.org")
        self.assertNotIn("discussion_url", article)
        with patch.object(disc, "request") as request:
            self.d["discussion"] = disc.sample(self.d)
        request.assert_not_called()
        out = attach_view(self.d)
        info = out["research_view"]["discussion"]
        self.assertEqual(info["status"], {"zhihu": "NOT_CONFIGURED"})
        self.assertEqual(info["refs"], [])
        self.assertEqual(out["research_budget"]["discussion_reserve"], 0)

    @patch.dict(os.environ, {"ZHIHU_ACCESS_SECRET":"secret", "DIGEST_PRIVATE_REPO":"owner/staging",
                             "DIGEST_PRIVATE_TOKEN":"token", "GITHUB_REPOSITORY_OWNER":"owner"}, clear=True)
    def test_private_and_budget(self):
        reply = {"Code": 0, "Data": {"Items": [{"Url": disc.ZH+"123/answer/4", "Summary": "private excerpt"}]}}
        with patch.object(disc, "request", return_value=reply) as request, \
                patch.object(disc, "private_blob", return_value={"sha":"a"*40}) as send:
            self.d["discussion"] = disc.sample(self.d)
        request.assert_called_once()
        self.assertEqual(self.d["discussion"]["refs"], [["H1", disc.ZH+"123/answer/4", None]])
        self.assertEqual(json.loads(send.call_args.args[0])["texts"], ["private excerpt"])
        out = attach_view(self.d)
        self.assertNotIn("private excerpt", compact_json(out))
        b = out["research_budget"]
        self.assertEqual([b["hard_limit"], b["max_view"], b["target_view"]], [80000, 70000, 65000])
        self.assertEqual(b["view_chars"] + b["discussion_reserve"] + b["receipt_reserve"] + b["reference_budget"], 80000)
        self.assertLessEqual(len(send.call_args.args[0]), b["discussion_reserve"])
        with patch.object(disc, "request", return_value={"private": False, "full_name": "owner/staging"}) as req:
            with self.assertRaises(ValueError):
                disc.private_blob("data", "owner/staging", "token")
            self.assertEqual(req.call_count, 1)

    @patch.dict(os.environ, {"ZHIHU_ACCESS_SECRET":"secret"}, clear=True)
    def test_failure_isolated(self):
        with patch.object(disc, "zhihu", side_effect=TimeoutError):
            status = disc.sample(self.d)["status"]
        self.assertEqual(status, {"zhihu": "PROBE_FAILED"})


if __name__ == "__main__":
    unittest.main()
