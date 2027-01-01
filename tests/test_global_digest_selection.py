"""Offline production-path regressions for capped news sources."""
from datetime import timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import global_digest_news as news
import global_digest_source_probe as probe
from global_digest_model_handoff import build, news_windows, select_candidates
from global_digest_selection import LIMITS
from global_digest_snapshot_research import normalize, stamp

NOW = "2026-12-26T19:40:00+08:00"
EARLY = "2026-12-26T07:41:00+08:00"
SUMMARY = "公告对适用范围和具体实施日期作了说明，并列出了此次调整覆盖的行业。"
HTML = ('<meta property="og:title" content="政策调整">'
        '<meta property="og:description" content="' + SUMMARY + '">'
        '<meta property="article:published_time" content="2026-12-26 07:41:00">'
        '<body>not collected</body>')


def row(name, key, title=None, when=NOW, summary=SUMMARY):
    return dict(source_id=name, url=f"https://example.org/{name}/{key}", published_at=when,
                title=title or f"消息称新款产品{key}限时开售", within_window_candidate=True,
                research_material={"text": summary})


def check_live_sources(snapshot, handoff):
    """PR-only validation. Index health is independent of a quiet news window."""
    added = {"wallstreetcn_rss", *news.PAGES}
    sources = {r["name"]: r for r in handoff["discovery_sources"] if r["name"] in added}
    cutoff = stamp(snapshot["cutoff_at"])
    for name in sorted(added):
        source = sources.get(name, {})
        records = [r for r in snapshot["rss_candidates"] if r["source_id"] == name]
        if source.get("status") not in ("PROBE_OK", "PARTIAL") or not records:
            raise AssertionError(("NEWS_SOURCE_UNAVAILABLE", name, source.get("status")))
        assert len(records) == (source.get("coverage") or {}).get("complete"), name
        for r in records:
            assert r["title"].strip() and r["url"].startswith("https://"), name
            text = r["research_material"]["text"]
            assert text.strip() != r["title"] and len(text.strip()) >= 20, name
            valid = cutoff - timedelta(hours=12) < stamp(r["published_at"]) <= cutoff
            assert r["within_window_candidate"] == (valid and stamp(r["observed_at"]) <= cutoff), name
    return {name: source["coverage"] for name, source in sources.items()}


class Ingestion(unittest.TestCase):
    def handoff(self, result):
        result.update(started_at=EARLY, finished_at=NOW)
        raw = dict(schema_version=3, started_at=EARLY, finished_at=NOW, results=[result])
        return build(normalize(raw, stamp(NOW)))

    def test_live_checks_distinguish_quiet_windows_from_failures(self):
        sources, records = [], []
        for name in ("wallstreetcn_rss", *news.PAGES):
            sources.append(dict(name=name, status="PROBE_OK", coverage={"complete": 1}))
            records.append(dict(row(name, 0, when="2026-12-25T20:00:00+08:00"),
                                within_window_candidate=False, observed_at=NOW))
        snapshot = dict(cutoff_at=NOW, rss_candidates=records)
        handoff = dict(discovery_sources=sources)
        self.assertEqual(len(check_live_sources(snapshot, handoff)), 4)
        for source in sources:
            source["status"] = "PROBE_FAILED"
            with self.assertRaises(AssertionError):
                check_live_sources(snapshot, handoff)
            source["status"] = "PROBE_OK"
        with self.assertRaises(AssertionError):
            check_live_sources(dict(snapshot, rss_candidates=[]), handoff)
        records[0]["research_material"]["text"] = ""
        with self.assertRaises(AssertionError):
            check_live_sources(snapshot, handoff)

    def test_metadata_only(self):
        article = news.article("url", HTML.encode())
        self.assertEqual(article["published_at"], EARLY)
        self.assertEqual(article["research_material"]["text"], SUMMARY)
        json_date = HTML.split('<meta property="article')[0] + (
            '<script type="application/ld+json">{"@type":"NewsArticle","headline":"政策调整",'
            '"datePublished":"2026-12-25T23:41:00Z"}</script>')
        self.assertEqual(stamp(news.article("url", json_date.encode())["published_at"]), stamp(EARLY))
        for bad in (HTML.replace("published_time", "modified_time"), HTML.replace(" 07:41:00", ""),
                    HTML.replace(SUMMARY, "政策调整"), HTML.replace("政策调整", "&lt;b&gt;")):
            with self.assertRaises(ValueError):
                news.article("url", bad.encode())

    def test_only_current_article_can_supply_publication_time(self):
        url = "https://news.ifeng.com/c/abc"
        page = HTML.split('<meta property="article')[0]
        unrelated = ('<script type="application/ld+json">{"@type":"NewsArticle",'
                     '"url":"https://news.ifeng.com/c/def","datePublished":"2026-12-26T20:41:00Z"}</script>')
        current = ('<script type="application/ld+json">{"@graph":[{"@type":"NewsArticle",'
                   '"url":"https://news.ifeng.com/c/abc","datePublished":"2026-12-25T23:41:00Z"}]}</script>')
        with self.assertRaises(ValueError):
            news.article(url, (page+unrelated).encode())
        self.assertEqual(stamp(news.article(url, (page+unrelated+current).encode())["published_at"]), stamp(EARLY))

    @patch("global_digest_news.time.sleep")
    def test_nbs_release_clock_and_summary_reach_only_the_correct_window(self, sleep):
        root = news.PAGES[news.NBS_RELEASES][0]
        paths = [f"./202612/t20261225_{i}.html" for i in range(4)]
        index = ''.join(f'<a href="{p}">公告</a>' for p in paths + [
            paths[0]+"?ref=other", "https://example.org/sj/zxfb/202612/t20261225_9.html",
            "http://www.stats.gov.cn/sj/zxfb/202612/t20261225_9.html", "/other/news.html"])
        page = ('<head><title>月度数据 - 国家统计局</title>'
                '<meta name="PubDate" content="2026-12-26 09:30:00"></head>'
                '<div class="TRS_Editor"><p>统计局</p><p>' + SUMMARY + '</p>'
                '<p>BODY_SENTINEL</p></div>')
        pages = [page, page.replace("09:30:00","07:40:00"), page.replace("09:30:00","19:40:01"),
                 page.replace("PubDate","LastModified")]
        with patch.object(news, "fetch", side_effect=[index.encode(), *(p.encode() for p in pages)]) as fetch:
            result = probe.run_one(news.NBS_RELEASES, lambda: news.page_feed(news.NBS_RELEASES), root)
        self.assertEqual(fetch.call_count, 5)
        out = self.handoff(result)
        r, = out["current_window_feed_candidates"]
        self.assertEqual(r["published_at"], "2026-12-26T09:30:00+08:00")
        self.assertEqual(r["url"], root + paths[0][2:])
        self.assertEqual(r["title"], "月度数据")
        self.assertEqual(r["research_material"]["text"], SUMMARY)
        self.assertNotIn("BODY_SENTINEL", str(out))
        self.assertEqual(out["research_view"]["source_errors"], {news.NBS_RELEASES:"NBS_TIME"})
        source = next(s for s in out["discovery_sources"] if s["name"] == news.NBS_RELEASES)
        self.assertEqual(source["status"], "PARTIAL")
        self.assertEqual(source["window"]["eligible"]["first"], r["published_at"])
        self.assertEqual(source["window"]["retained"]["count"], 1)

    def test_nbs_visible_time_metadata_conflict_and_no_update_fallback(self):
        url = news.PAGES[news.NBS_RELEASES][0] + "202612/t20261226_123.html"
        page = ('<meta name="ArticleTitle" content="统计公告">'
                '<meta name="description" content="' + SUMMARY + '">'
                '<span class="time">2026/12/26 09:30</span>')
        self.assertEqual(news.nbs_release(url, page.encode())["published_at"], "2026-12-26T09:30:00+08:00")
        for html in (page.replace("2026/", "更新时间：2026/"), page.replace(" 09:30",""),
                     page.replace('class="time"', 'class="update-time"'),
                     page.replace('<span', '<div class="modified"><span') + '</div>',
                     page.replace('<span', '<a href="/other"><span') + '</a>',
                     '<meta name="PubDate" content="2026-12-26 10:00">' + page,
                     page.replace(SUMMARY, "统计公告")):
            with self.assertRaises(ValueError):
                news.nbs_release(url, html.encode())

    @patch("global_digest_news.time.sleep")
    def test_normal_sampling_is_complete_even_when_index_is_larger(self, sleep):
        index = ''.join(f'<a href="/c/a{i}"></a>' for i in range(61)).encode()
        with patch.object(news, "fetch", side_effect=[index]+[HTML.encode()]*60) as fetch:
            result = probe.run_one("ifeng_news", lambda: news.page_feed("ifeng_news"), news.PAGES["ifeng_news"][0])
        self.assertEqual(fetch.call_count, 61)  # index plus 60 sampled pages
        self.assertTrue(fetch.call_args.args[0].endswith("/c/a60"))
        self.assertEqual(result["status"], "PROBE_OK")
        coverage = result["data"]["coverage"]
        self.assertFalse(coverage["limited"])
        self.assertEqual((coverage["links"], coverage["sampled"], coverage["complete"]), (61, 60, 60))
        self.assertFalse(self.handoff(result)["research_view"].get("source_errors"))

    @patch("global_digest_news.time")
    def test_time_limit_keeps_completed_pages(self, clock):
        clock.monotonic.side_effect = [0, 1, news.SOURCE_SECONDS]
        index = b'<a href="/c/a"></a><a href="/c/b"></a>'
        with patch.object(news, "fetch", side_effect=[index, HTML.encode()]):
            result = probe.run_one("ifeng_news", lambda: news.page_feed("ifeng_news"), news.PAGES["ifeng_news"][0])
        self.assertEqual(result["status"], "PARTIAL")
        out = self.handoff(result)
        self.assertEqual(out["research_view"]["source_errors"], {"ifeng_news": "TIME_LIMIT"})
        self.assertEqual(out["source_selection"]["ifeng_news"]["retained"], 1)

    @patch("global_digest_news.time.sleep")
    def test_partial_metadata_survives_to_view(self, sleep):
        for name, path in (("ifeng_news", "/c/abc"), ("zaobao_realtime", "/realtime/world/story20261226-1")):
            index = ''.join(f'<a href="{p}"></a>' for p in
                            [path, path+'?utm_source=x', 'https://example.org'+path, path+'2', path+'3'])
            with patch.object(news, 'fetch', side_effect=[index.encode(), HTML.encode(), b'', OSError()]):
                result = probe.run_one(name, lambda: news.page_feed(name), news.PAGES[name][0])
            self.assertEqual(result['status'], 'PARTIAL')
            self.assertEqual(result['data']['coverage'], dict(links=3, sampled=3, attempted=3, complete=1,
                                                              incomplete=1, errors=1, limited=True))
            d = self.handoff(result)
            self.assertEqual(d['research_view']['source_errors'], {name: 'REQUEST_FAILED'})
            self.assertEqual(d['source_selection'][name]['retained'], 1)
            self.assertEqual(d['current_window_feed_candidates'][0]['research_material']['kind'], 'META_DESCRIPTION')
            self.assertIn(news.PAGES[name][2] + '/' + name, d['research_view']['feed'][0])

    def test_block_stops_requests(self):
        error = HTTPError("url", 429, "limited", {}, None)
        with patch.object(news, 'fetch', side_effect=error) as fetch:
            result = probe.run_one('ifeng_news', lambda: news.page_feed('ifeng_news'), news.PAGES['ifeng_news'][0])
        self.assertEqual(result['status'], 'PROBE_FAILED')
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.handoff(result)['research_view']['source_errors'], {'ifeng_news': 'HTTP_429'})

    @patch("global_digest_news.time.sleep")
    def test_no_usable_pages_and_successful_retry(self, sleep):
        index = b'<a href="/c/abc"></a>'
        for responses, status, cause in (
            ([index, b''], 'PROBE_FAILED', 'NO_VALID_METADATA'),
            ([index, HTTPError('url', 403, 'forbidden', {}, None)], 'PROBE_FAILED', 'HTTP_403'),
            ([TimeoutError(), index, HTML.encode()], 'PROBE_OK', None),
        ):
            with self.subTest(status=status, cause=cause), patch.object(news, 'fetch', side_effect=responses):
                result = probe.run_one('ifeng_news', lambda: news.page_feed('ifeng_news'), news.PAGES['ifeng_news'][0])
                self.assertEqual(result['status'], status)
                view = self.handoff(result)['research_view']
                self.assertEqual(view.get('source_errors', {}).get('ifeng_news'), cause)

    def test_rss_requires_article_time_and_summary_and_scans_past_100(self):
        item = ('<item><title>新闻</title><link>https://wallstreetcn.com/articles/123</link>'
                '<pubDate>Sat, 26 Dec 2026 00:00:00 GMT</pubDate>'
                f'<description>{SUMMARY}</description></item>')
        items = [item.replace('pubDate','updated'), item.replace('GMT','invalid'), item.replace(SUMMARY,'新闻'),
                 item.replace('articles','other')] + [item.replace('123', str(i)) for i in range(101)]
        raw = ('<rss><channel>' + ''.join(items) + '</channel></rss>').encode()
        d = probe.parse_rss_candidates(raw, news.WALLSTREET)
        self.assertEqual(d['coverage']['complete'], 101)
        self.assertEqual(d['coverage']['incomplete'], 4)
        self.assertNotIn('discussion_url', d['items'][0])
        for src in (news.WALLSTREET, probe.ITHOME, probe.CNS_FINANCE, probe.NEWS_FEEDS['huxiu_rss'][0]):
            self.assertTrue(probe.parse_rss_candidates(raw, src)['items'][-1]['url'].endswith('/100'))


class Selection(unittest.TestCase):
    def test_window_diagnostics_compare_sources_in_beijing_time(self):
        source = "ithome_rss"
        rows = [row(source, 1, when="2026-12-25T23:41:00Z"), row(source, 2)]
        result, = news_windows([{"name": source}], rows, rows[1:])
        self.assertEqual(result["window"]["eligible"], {"count": 2, "first": EARLY, "last": NOW})
        self.assertEqual(result["window"]["retained"], {"count": 1, "first": NOW, "last": NOW})
        self.assertEqual(rows[0]["published_at"], "2026-12-25T23:41:00Z")

    def test_huxiu_earlier_evidence_competes_with_recent_articles(self):
        source = "huxiu_rss"
        early = row(source, "policy", "国务院公布新规，扩大就业支持范围", EARLY)
        latest = [row(source, i) for i in range(30)]
        duplicate = row("cns_society_rss", "copy", latest[0]["title"])
        selected, counts = select_candidates([duplicate, early, *latest])
        self.assertIn(early, selected)
        self.assertEqual(counts[source], dict(limit=20, eligible=31, retained=20,
                                               duplicates=1, excluded_by_limit=10))
        self.assertEqual(duplicate["title"], selected[0]["title"])
        self.assertEqual(selected[0]["also_reported"][0]["url"], latest[0]["url"])

    def test_full_source_does_not_discard_a_story_with_another_source(self):
        title = "本地行业调查进展"
        better = row("ifeng_news", 100, title, summary="行业研究院公告公布本地调查详情和实施日期。")
        copy = row("wallstreetcn_rss", 200, title, summary="本地行业调查详情。")
        full = [row("ifeng_news", i, f"第{i}批政策正式生效，央行公告下调利率25个基点")
                for i in range(10)]
        for articles in (full+[better, copy], [copy, better]+full[::-1]):
            selected, stats = select_candidates(articles)
            self.assertEqual(len(selected), 11)
            self.assertEqual(stats["wallstreetcn_rss"]["retained"], 1)
            self.assertEqual(stats["ifeng_news"]["duplicates"], 1)
            winner, = [r for r in selected if r["title"] == title]
            self.assertEqual(winner["url"], copy["url"])
            self.assertEqual(winner["also_reported"][0]["url"], better["url"])

    def test_conflicting_facts_survive_dedup_and_view(self):
        from global_digest_research_budget import group_rows
        title = "当地交通主管部门批准跨海大桥项目年内正式开工建设"
        cases = [
            (title, title.replace("批准", "未批准"), SUMMARY, SUMMARY),
            ("央行下调利率10个基点", "央行下调利率25个基点", SUMMARY, SUMMARY),
            ("投资总额调整为100万元", "投资总额调整为100亿元", SUMMARY, SUMMARY),
            ("道路通行情况", "道路通行情况", "事故造成15个收费站封闭。", "事故造成40个收费站封闭。"),
            ("救援最新消息", "救援最新消息", "事故造成1人受伤，3人失联。", "事故造成1人受伤，5人失联。"),
            ("央行公告", "央行公告", "下调10个基点，涉及2个期限。", "下调25个基点，涉及2个期限。"),
            ("电力需求情况", "电力需求情况", "用电需求提高两成。", "用电需求减少两成。"),
        ]
        for left, right, text1, text2 in cases:
            a = row("ifeng_news", 1, left, summary=text1)
            b = row("zaobao_realtime", 2, right, summary=text2)
            for url in (b["url"], a["url"]):
                with self.subTest(left=left, url=url):
                    selected, _ = select_candidates([a, dict(b, url=url)])
                    self.assertEqual(len(selected), 2)
                    groups, _ = group_rows(selected)
                    self.assertEqual(sum(map(len, groups.values())), 2)

    def test_reworded_statistics_share_one_slot_without_merging_other_periods(self):
        text = "国家能源局公布11月全社会用电量为8720亿千瓦时，同比增幅为4.3%，增速较前两个月回升。"
        a = row("ithome_rss", 1, "11月全社会用电量8720亿千瓦时，同比增长4.3%", summary=text)
        b = row("cns_finance_rss", 2, "11月中国用电量增速回升", summary="记者获悉，" + text)
        c = row("cns_finance_rss", 3, "2026年11月份全社会用电量同比增长4.3%", summary=text)
        d = dict(b, url=b["url"]+"0", title="12月中国用电量增速回升",
                 research_material={"text": text.replace("11月", "12月")})
        selected, _ = select_candidates([a, b, c, d])
        self.assertEqual(len(selected), 2)
        self.assertIn(d, selected)
        self.assertEqual(sum(len(r.get("also_reported", [])) for r in selected), 2)

    def test_shared_background_does_not_merge_different_subjects(self):
        description = "平台今天发布最新版本，包含多项兼容性更新，并公布分批升级时间表。"
        for a, b in [("厂商推出 macOS 27.3 正式版更新", "厂商推出 watchOS 27.3 正式版更新"),
                     ("甲集团首批生活物资发往地震灾区", "乙企业首批救援物资发往地震灾区")]:
            items = [row("ithome_rss", i, t, summary=description) for i, t in enumerate((a, b))]
            self.assertEqual(len(select_candidates(items)[0]), 2)

    def test_risk_beats_deals_and_low_information_repetition(self):
        from global_digest_selection import information_value as rank
        risk = row("ithome_rss", 1, "平台上架假冒模型，发现恶意软件", EARLY)
        deal = row("ithome_rss", 2, "449 → 188 元：手机配件京东自营新低")
        facts = row("ithome_rss", 3, "用户服务有变化", summary="企业将关闭部分网点，原合同客户需在下月前登记迁移。" * 8)
        noise = row("ithome_rss", 4, "AAA行业座谈", summary="交流发展经验。" * 40)
        self.assertLess(rank(risk), rank(facts))
        self.assertLess(rank(facts), rank(noise))
        self.assertLess(rank(noise), rank(deal))

    def test_all_quotas_after_duplicates_and_value_not_time(self):
        for name, limit in LIMITS.items():
            important = row(name, "early", "国家数据局明确公共数据使用规则", EARLY)
            items = [row(name, i) for i in range(limit)]
            copy = dict(important, url=important["url"]+'?utm_source=share', published_at=NOW)
            rows = [dict(important, within_window_candidate=False), copy] + items + [important]
            selected, stats = select_candidates(rows)
            self.assertEqual(stats[name], dict(limit=limit, eligible=limit+2, retained=limit,
                                                duplicates=1, excluded_by_limit=1))
            self.assertIn(important['url'], [r['url'] for r in selected])
            reversed_rows = [dict(r, published_at=NOW if r["published_at"]==EARLY else EARLY)
                             for r in reversed(rows)]
            self.assertEqual({r['url'] for r in selected},
                             {r['url'] for r in select_candidates(reversed_rows)[0]})

    def test_summary_progress_beats_longer_routine_items(self):
        name = "ifeng_news"
        background = [row(name, i, f"第{i}场行业交流会举行", summary="各方围绕未来发展交流意见。" * 12)
                      for i in range(LIMITS[name])]
        update = row(name, "update", "当地电力项目进展", EARLY, "电网公司称该项目已投运，能向周边地区提供能源。")
        rows, _ = select_candidates(background + [update])
        self.assertIn(update, rows)

    def test_cross_source_copy_and_substantive_updates(self):
        title = "央行宣布下调金融机构存款准备金率0.5个百分点"
        a = row("wallstreetcn_rss", "a", title)
        b = row("ifeng_news", "b", "快讯：" + title, summary=SUMMARY[:22])
        c = row("zaobao_realtime", "c", title.replace("0.5","0.25"))
        d = row("cns_finance_rss", "d", title.replace("下调","上调"))
        selected, stats = select_candidates([a, b, c, d])
        self.assertEqual(len(selected), 3)
        self.assertEqual(selected[0]['also_reported'][0]['url'], b['url'])
        self.assertEqual(stats['ifeng_news']['duplicates'], 1)
        self.assertEqual(stats['ithome_rss']['retained'], 0)

    def test_figure_in_summary_and_conflicting_update(self):
        title = "北部地区跨海交通工程正式通车"
        summary = "跨海交通工程连接两个临海城市，通车后车辆无需再经高速绕行，行车时间显著缩短。"
        a = row("ithome_rss", "a", title + "，全长120公里", summary=summary)
        b = row("cns_finance_rss", "b", "我国" + title, summary=summary + "全长120公里。")
        c = row("ifeng_news", "c", title + "，全长125公里", summary=summary)
        selected, _ = select_candidates([a, b, c])
        self.assertEqual(len(selected), 2)
        self.assertIn(c["url"], [r["url"] for r in selected])

    def test_existing_source_does_not_use_new_quota(self):
        a = row("cns_society_rss", "a", "多地开展公共交通检查")
        b = row("ifeng_news", "b", a["title"] + "！")
        selected, stats = select_candidates([b, a])
        self.assertEqual([r["source_id"] for r in selected], ["cns_society_rss"])
        self.assertEqual(stats["ifeng_news"]["duplicates"], 1)


if __name__ == '__main__':
    unittest.main()
