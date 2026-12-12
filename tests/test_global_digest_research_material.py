"""Regression and read-only live smoke check for simple digest screening."""
import datetime as dt
import json
import sys
import unittest
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from global_digest_research_material import MAX_CHARS, material, compact_groups, publishable_candidate
from global_digest_source_probe import parse_rss_candidates, rss_probe, NEWS_FEEDS, FED_PRESS_FEED
from global_digest_model_handoff import build, write_private
import tempfile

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

    def test_no_public_leak(self):
        s=fixture()
        clue=dict(s["rss_candidates"][0],within_window_candidate=False,published_at=None)
        s["rss_candidates"].append(clue)
        public=build(s)
        self.assertEqual(public["schema_version"],2)
        self.assertNotIn("RAW_BODY_SENTINEL",json.dumps(public))
        row=public["current_window_feed_candidates"][0]
        self.assertNotIn("research_material",row)
        self.assertNotIn("research_material",json.dumps(public))
        private=build(s,private=True)
        self.assertEqual(private["schema_version"],3)
        self.assertEqual(private["material_coverage"]["with_text"],1)
        self.assertEqual(len(private["current_window_feed_candidates"][0]["research_material"]["text"]),300)
        self.assertNotIn("RAW_BODY_SENTINEL",json.dumps(private))
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"private.json"
            write_private(p,s)
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
            self.assertEqual(json.loads(p.read_text()),private)
            with self.assertRaises(FileExistsError):
                write_private(p,s)
        self.assertNotIn("research_material",public["unverified_feed_clues"][0])

    def test_explicit_reuse_and_origin(self):
        row=dict(fixture()["rss_candidates"][0],source_id="fed_press_rss",
                 source=FED_PRESS_FEED,url="https://www.federalreserve.gov/newsevents/pressreleases/fixture.htm")
        out=publishable_candidate(row)
        self.assertEqual(out["material_status"],"REUSABLE_SOURCE_DESCRIPTION")
        self.assertEqual(len(out["research_material"]["text"]),300)
        self.assertEqual(publishable_candidate(dict(row,url="https://example.test/news"))["research_material"]["text"],"")
        self.assertEqual(publishable_candidate(dict(row,source="https://example.test/rss"))["research_material"]["text"],"")
        row["research_material"]["text"]="copyright third-party content"
        self.assertEqual(publishable_candidate(row)["research_material"]["text"],"")

    def test_exact_group_keeps_sources_and_distinct_topics(self):
        row=fixture()["rss_candidates"][0]
        items=[row,dict(row,source_id="second"),dict(row,title="Another topic")]
        groups=compact_groups(items)
        self.assertEqual(len(groups),2)
        self.assertEqual(len(groups[0]["entries"]),2)
        self.assertEqual(len(groups[1]["entries"]),1)

def live():
    feeds={**{n:u for n,(u,_) in NEWS_FEEDS.items()},
           "fed_press_rss":FED_PRESS_FEED,
           "techmeme_rss":"https://www.techmeme.com/feed.xml",
           "hacker_news_rss":"https://news.ycombinator.com/rss",
           "ithome_rss":"https://www.ithome.com/rss/",
           "google_trends_us_rss":"https://trends.google.com/trending/rss?geo=US"}
    now=dt.datetime.now(dt.timezone.utc)
    def one(pair):
        name,url=pair
        try:
            rows=[]
            for item in rss_probe(url)["items"]:
                if not item.get("published_at"):
                    continue
                date=dt.datetime.fromisoformat(item["published_at"])
                if now-dt.timedelta(hours=12)<date<=now:
                    rows.append(dict(item,source_id=name,source=url,within_window_candidate=True))
            groups=compact_groups(rows)
            counts=Counter(x["research_material"]["kind"] for x in rows)
            assert all(len(x["research_material"]["text"])<=MAX_CHARS for x in rows)
            snapshot={"cutoff_at":now.isoformat(),"probe_started_at":now.isoformat(),"market_candidates":{},"rss_candidates":rows}
            packet=build(snapshot,private=True)
            published=packet["current_window_feed_candidates"]
            assert packet["material_coverage"]["candidate_count"]==len(rows)
            assert "research_material" not in json.dumps(build(snapshot))
            return {"source":name,"status":"OK","items":len(rows),"groups":len(groups),
                    "private_material_count":sum(bool(x["research_material"]["text"]) for x in published),
                    "private_chars":sum(len(x["research_material"]["text"]) for x in published),
                    "material_counts":dict(counts),"chars":sum(len(x["research_material"]["text"]) for x in rows),
                    "related_links":sum(len(x["related_news"]) for x in rows)}
        except Exception as exc:
            return {"source":name,"status":"FAILED","error_type":type(exc).__name__}
    with ThreadPoolExecutor(max_workers=6) as pool:
        result=list(pool.map(one,feeds.items()))
    for row in result:
        print("SIMPLE_SCREENING "+json.dumps(row,sort_keys=True))
    print("SIMPLE_TOTAL "+json.dumps({"sources_ok":sum(x["status"]=="OK" for x in result),
          "sources_total":len(result),"items":sum(x.get("items",0) for x in result),
          "chars":sum(x.get("chars",0) for x in result),
          "private_material_count":sum(x.get("private_material_count",0) for x in result)}))
    if not any(x["status"]=="OK" and x.get("items",0) for x in result):
        raise SystemExit("NO_LIVE_RESEARCH_MATERIAL")

if __name__=="__main__":
    if "--live" in sys.argv:
        live()
    else:
        unittest.main()
