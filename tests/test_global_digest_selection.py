"""Offline production-path regressions for the five capped news sources."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import global_digest_news as news
import global_digest_source_probe as probe
from global_digest_model_handoff import build, select_candidates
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


class Ingestion(unittest.TestCase):
    def test_metadata_only(self):
        article = news.article("url", HTML.encode())
        self.assertEqual(article["published_at"], EARLY)
        self.assertEqual(article["research_material"]["text"], SUMMARY)
        json_date = HTML.split('<meta property="article')[0] + '{"datePublished":"2026-12-25T23:41:00Z"}'
        self.assertEqual(stamp(news.article("url", json_date.encode())["published_at"]), stamp(EARLY))
        for bad in (HTML.replace("published_time", "modified_time"), HTML.replace(" 07:41:00", ""),
                    HTML.replace(SUMMARY, "政策调整"), HTML.replace("政策调整", "&lt;b&gt;")):
            with self.assertRaises(ValueError):
                news.article("url", bad.encode())

    @patch("global_digest_news.time.sleep")
    def test_partial_metadata_survives_to_view(self, sleep):
        for name, path in (("ifeng_news", "/c/abc"), ("zaobao_realtime", "/realtime/world/story20261226-1")):
            index = ''.join(f'<a href="{p}"></a>' for p in
                            [path, path+'?utm_source=x', 'https://example.org'+path, path+'2', path+'3'])
            with patch.object(news, 'fetch', side_effect=[index.encode(), HTML.encode(), b'', OSError()]):
                result = probe.run_one(name, lambda: news.page_feed(name), news.PAGES[name][0])
            self.assertEqual(result['status'], 'PARTIAL')
            self.assertEqual(result['data']['coverage'], dict(links=3, attempted=3, complete=1,
                                                              incomplete=1, errors=1, limited=True))
            result.update(started_at=EARLY, finished_at=NOW)
            data = normalize(dict(schema_version=3, started_at=EARLY, finished_at=NOW, results=[result]), stamp(NOW), {})
            d = build(data)
            self.assertEqual(d['source_selection'][name]['retained'], 1)
            self.assertEqual(d['current_window_feed_candidates'][0]['research_material']['kind'], 'META_DESCRIPTION')
            self.assertIn(news.PAGES[name][2] + '/' + name, d['research_view']['feed'])

    def test_block_stops_requests(self):
        error = HTTPError("url", 429, "limited", {}, None)
        with patch.object(news, 'fetch', side_effect=error) as fetch:
            result = probe.run_one('ifeng_news', lambda: news.page_feed('ifeng_news'), news.PAGES['ifeng_news'][0])
        self.assertEqual(result['status'], 'PROBE_FAILED')
        self.assertEqual(fetch.call_count, 1)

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
        for src in (news.WALLSTREET, probe.ITHOME, probe.CNS_FINANCE):
            self.assertTrue(probe.parse_rss_candidates(raw, src)['items'][-1]['url'].endswith('/100'))


class Selection(unittest.TestCase):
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
