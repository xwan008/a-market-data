"""Regression tests for bounded RSS material and the single digest handoff."""
import datetime as dt
import hashlib
import json
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import global_digest_source_probe as probe
from global_digest_snapshot_research import normalize, stamp
from global_digest_research_material import MAX_CHARS, material
from global_digest_source_probe import parse_rss_candidates
from global_digest_model_handoff import build
from global_digest_research_budget import compact_json, references, attach_view, HARD_LIMIT, MAX_VIEW, pack_batches

CUT = "2026-12-12T11:41:00+00:00"

def fixture():
    row = {"url":"https://example.test/story","title":"fixture title",
           "source_id":"fixture","published_at":CUT,"within_window_candidate":True,
           "research_material":{"kind":"RSS_EXCERPT","text":"a"*300,"field":"description","truncated":True},
           "description":"RAW_BODY_SENTINEL","content_encoded":"RAW_BODY_SENTINEL"}
    return {"cutoff_at":CUT,"probe_started_at":CUT,"market_candidates":{},"rss_candidates":[row]}

class ResearchMaterialTests(unittest.TestCase):
    def test_clean_bound_and_placeholder(self):
        item = ET.fromstring("<item><description>&lt;p&gt;"+("信息"*200)+"&lt;/p&gt;&lt;script&gt;bad&lt;/script&gt;</description></item>")
        m=material(item,"title")
        self.assertEqual(m["kind"],"RSS_EXCERPT")
        self.assertLessEqual(len(m["text"]),MAX_CHARS)
        self.assertNotIn("bad",m["text"])
        item=ET.fromstring("<item><description>Comments</description></item>")
        self.assertEqual(material(item,"title")["kind"],"TITLE_ONLY")

    def test_parser(self):
        raw=b'<rss><channel><item><title>Topic</title><link>https://example.test/1</link><description>Useful source description.</description><pubDate>Sat, 12 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>'
        row=parse_rss_candidates(raw,"https://example.test/rss")["items"][0]
        self.assertEqual(row["research_material"]["text"],"Useful source description.")
        self.assertEqual(row["research_material"]["kind"],"RSS_DESCRIPTION")

    def test_single_handoff_only_bounded_material(self):
        s=fixture()
        s["rss_candidates"].append(dict(s["rss_candidates"][0],within_window_candidate=False,published_at=None))
        out=build(s)
        self.assertEqual(out["schema_version"],3)
        self.assertEqual(out["material_coverage"]["with_text"],1)
        self.assertEqual(len(out["current_window_feed_candidates"][0]["research_material"]["text"]),300)
        self.assertNotIn("RAW_BODY_SENTINEL",json.dumps(out))
        self.assertNotIn("research_material",out["unverified_feed_clues"][0])
        row=s["rss_candidates"][0]
        row["research_material"]["text"]="x"*301
        with self.assertRaisesRegex(ValueError,"INVALID_RESEARCH_MATERIAL_LENGTH"):
            build(s)

    def test_remove_repeated_headline_before_summary_limit(self):
        headline = "Long headline " * 20 + "ends"
        def extract(desc, title=headline):
            item = ET.Element("item")
            ET.SubElement(item,"description").text = desc
            return material(item, title)
        tail = "The correction gives a different estimate."
        self.assertEqual(extract(headline + " — " + tail)["text"], tail)
        byline = "Reporter / Paper:\n"
        item = extract(byline + headline + " — " + tail, headline + " (Reporter/Paper)")
        self.assertEqual(item["text"], byline + tail)
        self.assertFalse(item["truncated"])
        self.assertEqual(extract("企业确认尚未批准。", "企业确认")["text"], "企业确认尚未批准。")
        self.assertIn("25%", extract("费率升至25% — 具体日期未定", "费率升至35%")["text"])
        self.assertEqual(extract("说法。", "说法")["kind"], "TITLE_ONLY")

    def test_pack_mixed_sources_and_exact_size(self):
        rows = [[["F" + str(i)], "跨组🧭", "D换行\n数据"] for i in range(1, 24)]
        batches, manifest = pack_batches({"one":rows[:3],"two":rows[3:21],"three":rows[21:]})
        self.assertEqual([list(batch) for batch in batches], [["one","two"], ["two","three"]])
        self.assertEqual([n for n, _ in manifest["feed"]], [20, 3])
        self.assertEqual([r for b in batches for g in b.values() for r in g], rows)
        self.assertEqual([len(compact_json(b)) for b in batches], [n for _,n in manifest["feed"]])
        remaining = 5000 - len(compact_json({"组":[""]}))
        b, m = pack_batches({"组":["字"*remaining, "a", "b"*(remaining+1)],"尾":["last"]})
        self.assertEqual(m["feed"][0], [1,5000])
        self.assertEqual(m["feed"][2], [1,5001])
        self.assertEqual(len(b), 4)
        self.assertEqual(pack_batches({}), ([], {"feed":[]}))

    def test_no_full_content_fallback(self):
        item=ET.fromstring('<item xmlns:content="http://purl.org/rss/1.0/modules/content/"><content:encoded>FULL_BODY</content:encoded></item>')
        self.assertEqual(material(item,"title")["kind"],"TITLE_ONLY")

    def test_handoff_preserves_sources_and_distinct_topics(self):
        s=fixture()
        row=s["rss_candidates"][0]
        s["rss_candidates"]=[row,dict(row,source_id="second"),dict(row,title="Another topic")]
        out=build(s)
        self.assertEqual(out["material_coverage"]["candidate_count"],3)
        rows=out["current_window_feed_candidates"]
        self.assertEqual([x["source_id"] for x in rows],["fixture","second","fixture"])
        self.assertEqual([x["title"] for x in rows],["fixture title","fixture title","Another topic"])
        self.assertEqual(out["research_budget"]["feed_unique"],2)
        view=out["research_view"]
        groups=[r for batch in view["feed"] for rows in batch.values() for r in rows]
        self.assertEqual(groups[0][0],["F1","F2"])
        self.assertEqual(groups[1][1],"Another topic")
        self.assertEqual(len(groups[0][2][1:]),300)
        self.assertEqual(set(references(out,["F1","F2"])),{"F1","F2"})

    def test_adaptive_budget_keeps_titles_and_reference_ids(self):
        s=fixture()
        row=s["rss_candidates"][0]
        s["rss_candidates"]=[dict(row,title=f"Unique {i}",url=f"https://example.test/{i}") for i in range(400)]
        out=build(s)
        view=out["research_view"]
        budget=out["research_budget"]
        self.assertEqual(budget["status"],"OK")
        self.assertLessEqual(budget["view_chars"],MAX_VIEW)
        self.assertEqual(budget["view_chars"],len(compact_json(view)))
        self.assertEqual(budget["view_chars"]+budget["reference_budget"]+budget["receipt_reserve"],HARD_LIMIT)
        rows=[r for batch in view["feed"] for group in batch.values() for r in group]
        self.assertEqual(len(rows),400)
        self.assertEqual({r[1] for r in rows},{f"Unique {i}" for i in range(400)})
        self.assertTrue(all(len(r[2][1:])<=budget["description_limit"] for r in rows))
        self.assertLess(budget["description_limit"],300)
        self.assertEqual(budget["version"],2)
        for group, (count, size) in zip(view["feed"], view["batch_manifest"]["feed"], strict=True):
            self.assertEqual(count, sum(map(len, group.values())))
            self.assertLessEqual(count, 20)
            self.assertEqual(size, len(compact_json(group)))
            self.assertLessEqual(size, 5000)
        with self.assertRaisesRegex(ValueError,"REFERENCE_BUDGET_EXCEEDED"):
            references(out,[f"F{i}" for i in range(1,401)])

    def test_calendar_precision_survives_budgeted_handoff(self):
        s=fixture()
        shared={"source_url":"https://example.test/calendar","observed_by_cutoff":True,
                "adjustments_verified":False}
        timed=dict(shared,title="Timed release",region="China",
                   schedule_kind="published_preliminary_plan",beijing_at="2026-12-15T10:00:00+08:00")
        dated=dict(shared,title="Customs release",region="China",
                   schedule_kind="reprinted_annual_calendar",beijing_date="2026-12-16",
                   time_precision="date",official_announcement_url="https://example.test/official")
        ranged=dict(shared,title="Fed meeting",region="US",schedule_kind="official_meeting_calendar",
                    local_start_date="2026-12-15",local_end_date="2026-12-16",
                    timezone="America/New_York",time_precision="local_date_range",projection=False)
        s["upcoming_schedule_candidates"]=[timed]
        s["date_only_schedule_candidates"]=[dated,ranged,dict(dated,observed_by_cutoff=False)]
        out=build(s)
        rows=out["research_view"]["calendar"]
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[0],["Timed release","2026-12-15T10:00:00+08:00","China",
                                  "published_preliminary_plan",shared["source_url"],False])
        self.assertIsNone(rows[1][1])
        self.assertEqual(rows[1][6],{"beijing_date":"2026-12-16","time_precision":"date",
                                      "official_announcement_url":"https://example.test/official"})
        self.assertIsNone(rows[2][1])
        self.assertEqual(rows[2][6],{"local_start_date":"2026-12-15","local_end_date":"2026-12-16",
                                      "timezone":"America/New_York","time_precision":"local_date_range",
                                      "projection":False})
        self.assertEqual(out["research_budget"]["view_chars"],len(compact_json(out["research_view"])))
        self.assertEqual(out["research_budget"]["view_chars"]+out["research_budget"]["reference_budget"]+
                         out["research_budget"]["receipt_reserve"],HARD_LIMIT)

    def test_title_overflow_is_explicit_and_raw_data_survives(self):
        s=fixture()
        row=s["rss_candidates"][0]
        s["rss_candidates"]=[dict(row,title=f"{i}"+("完整标题"*70),url=f"https://example.test/{i}") for i in range(300)]
        out=build(s)
        self.assertEqual(out["research_budget"]["status"],"TITLE_BUDGET_EXCEEDED")
        self.assertIsNone(out["research_view"])
        self.assertEqual(len(out["current_window_feed_candidates"]),300)

class CalendarTests(unittest.TestCase):
    def handoff(self, cut, entries):
        results = [dict(name=name, status=status, source="fixture", data=data,
                        started_at=cut, finished_at=cut) for name, status, data in entries]
        snapshot = normalize(dict(schema_version=3, results=results, started_at=cut, finished_at=cut),
                             stamp(cut))
        result = build(snapshot)
        self.assertEqual(result["calendar_source_status"], result["research_view"]["calendar_status"])
        return snapshot, result["research_view"]

    def test_failed_parse_is_not_an_empty_calendar(self):
        # A bad second row invalidates only its own source, even on a shared URL.
        shared = "https://example.test/calendar"
        valid = dict(source_url=shared, events=[dict(title="Release", beijing_at="2026-12-13T09:00:00+08:00")])
        release = dict(title="CPI", beijing_at="2026-12-14T21:30:00+08:00", region="US",
                       source_url=shared, schedule_kind="published_release_calendar")
        bls = dict(source_url=shared, events=[release, dict(release, beijing_at=None)])
        name = "bls_2026_12"
        snapshot, view = self.handoff(CUT, [("nbs_annual_schedule","PROBE_OK",valid),
                                            (name,"PROBE_OK",bls), ("fed_meeting_calendar","PROBE_FAILED",{})])
        self.assertEqual(snapshot["schedule_parse_errors"], [{"source":name,"reason":"BLS_TIME_MISSING"}])
        self.assertEqual(view["calendar_rechecks"], {name: "https://www.bls.gov/schedule/2026/12_sched_list.htm"})
        self.assertEqual(view["calendar_status"], {name:"PARSE_FAILED","nbs_annual_schedule":"PROBE_OK",
                                                   "fed_meeting_calendar":"PROBE_FAILED"})
        self.assertEqual([e[0] for e in view["calendar"]], ["Release"])
        bls["events"] = [dict(release, beijing_at="2026-12-28T21:30:00+08:00")]
        _, view = self.handoff(CUT, [(name,"PROBE_OK",bls)])
        self.assertEqual(view["calendar_status"][name], "PROBE_OK")
        self.assertNotIn("calendar_rechecks", view)
        self.assertFalse(view["calendar"])

    def test_customs_year_boundary_and_partial_failure(self):
        day = dt.date(2026,12,25)
        self.assertEqual(len(list(probe.customs_jobs(day-dt.timedelta(days=1)))), 1)
        jobs = list(probe.customs_jobs(day))
        current, following = "customs_annual_schedule", "customs_annual_schedule_2027"
        self.assertEqual([j[0] for j in jobs], [current, following])
        with patch.object(probe, "customs_calendar", side_effect=lambda year: year):
            self.assertEqual([fn() for _,fn,_ in jobs], [2026,2027])
            self.assertEqual([fn() for _,fn,_ in probe.customs_jobs(dt.date(2027,1,1))], [2027])
        def schedule(year, dates):
            return dict(year=year, source_url=probe.customs_source(year), schedule_kind="reprinted_annual_calendar",
                        events=[dict(title="Test", beijing_date=d) for d in dates])
        dec = (current, "PROBE_OK", schedule(2026, ["2026-12-31"]))
        jan = (following, "PROBE_OK", schedule(2027, ["2027-01-01","2027-01-02"]))
        cut = "2026-12-24T23:41:00+00:00"
        for entries, expected in [([dec,jan], ["2026-12-31","2027-01-01"]),
                                  ([dec,(following,"PROBE_FAILED",{})], ["2026-12-31"]),
                                  ([(current,"PROBE_FAILED",{}),jan], ["2027-01-01"])]:
            _, view = self.handoff(cut, entries)
            self.assertEqual([row[6]["beijing_date"] for row in view["calendar"]], expected)
            self.assertTrue(all(row[1] is None for row in view["calendar"]))
            self.assertEqual(view["calendar_status"], {name:status for name,status,_ in entries})

    def test_reprinted_calendar_is_bound_to_the_verified_image(self):
        digest, rows = probe.CUSTOMS_IMAGE_TABLES[2027]
        self.assertEqual(len(digest), 64)
        with patch.object(probe,"get",return_value=(b"changed","image/jpeg")):
            with self.assertRaisesRegex(ValueError,"CUSTOMS_IMAGE_CHANGED"):
                probe.customs_calendar(2027)
            fixture = (hashlib.sha256(b"changed").hexdigest(),rows)
            with patch.dict(probe.CUSTOMS_IMAGE_TABLES, {2027:fixture}):
                data = probe.customs_calendar(2027)
        self.assertEqual(len(data["events"]), 11)
        self.assertEqual({e["title"] for e in data["events"]}, {"中国海关统计快讯"})
        self.assertEqual(data["schedule_kind"], "reprinted_annual_calendar")
        self.assertFalse(any(e["beijing_date"].startswith("2027-02") for e in data["events"]))
        _, view = self.handoff("2027-01-07T11:40:00+00:00", [("customs_annual_schedule","PROBE_OK",data)])
        self.assertEqual(len(view["calendar"]),1)
        self.assertEqual(view["calendar"][0][6]["beijing_date"],"2027-01-14")
        self.assertIsNone(view["calendar"][0][1])

    def test_word_calendar_identity_and_complete_table(self):
        rows = [probe.CUSTOMS_HEADER] + [[f"{m}月","","","",""] for m in range(1,13)]
        rows[1][1] = "1日 星期六"
        def doc(year, rows):
            table = "".join("\x07".join(row)+"\x07\x07" for row in rows)
            return bytes.fromhex("d0cf11e0a1b11ae1") + (f"{year}年中国海关统计数据公布时间表\r"+table).encode("utf-16le")
        with patch.object(probe,"get",return_value=(doc(2028,rows),"application/msword")):
            result = probe.customs_calendar(2028)
        self.assertEqual(result["events"], [dict(title="中国海关统计快讯",beijing_date="2028-01-01",time_precision="date")])
        self.assertIn("/2027/12/2028", result["source_url"])
        for raw in (doc(2027,rows), doc(2028,rows[:-1]), doc(2028,rows+rows)):
            with self.assertRaises(ValueError):
                probe.customs_events(probe.customs_doc_rows(raw,2028),2028)
        rows[1][1] = "1日星期一"
        with self.assertRaisesRegex(ValueError,"WEEKDAY_MISMATCH"):
            probe.customs_events(probe.customs_doc_rows(doc(2028,rows),2028),2028)

if __name__=="__main__":
    unittest.main()
