"""Consumer-only tests, with different frozen, industry and priority orders."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import render_trend_buy_report as report


class BuyReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "research").mkdir()
        groups, packets, health, items = [], [], {}, []
        self.notes = dict(run_id="result-22", summary="研究摘要", industries={},
                          overall="比较说明", priority={}, candidate_run_id="11")
        for key, codes in (("S1", ["000003", "000001"]), ("S2", ["600002"])):
            code = codes[-1]
            obs = dict(industry_code=key, episode_id=key+"#1", status="ASSESSED", health="放缓",
                       protection_status="持有", protection_change_vs_previous_observation="IMPROVED")
            health[key] = obs
            groups.append(dict(industry_code=key, trend_name="主题"+key, monitoring_eligible=True,
                python_top5=dict(industry_code=key, selected_codes=codes), selection_status="COMPLETE",
                top1_code=code, candidate_status="ELIGIBLE",
                candidate=dict(code=code, industry_code=key, current_price=9.5, trend_phase="REPAIRING")))
            packets.append(dict(industry_code=key, companies=[dict(code=c, frozen_company=dict(
                code=c, name="股票"+c[-1], industry_code=key)) for c in reversed(codes)]))
            items.insert(0, dict(code=code, rank=2-len(items), watch_only=key=="S1", industry_health=obs))
            self.notes["industries"][key] = dict(title=key+"结论", detail="反证和风险")
            self.notes["priority"][code] = dict(evidence=code+"证据|换行\n测试",
                                               risk="排序理由和风险", condition="等待条件")
        raw = json.dumps(dict(schema_version=2, signals=[dict(industry_codes=["S1", "S2"],
            industry_names=["行业甲", "行业乙"], industry_health=health,
            industry_lifecycles=list(health.values()))])).encode()
        (self.root / "research/trend_handoff.json").write_bytes(raw)
        self.view = dict(trade_date="2026-12-30", run_id="result-22", actions_run_id="22",
            published_commit="a"*40, selection_policy=report.views.handoff.TOP1_POLICY,
            source_blobs=dict(industry_handoff_sha=report.views.blob(raw), company_research_admission_sha="adm"),
            snapshot_validation="PASS", live_readback_verified=True, groups=groups,
            monitoring_codes=["000001", "600002"], cross_industry_priority=dict(status="RANKED", items=items))
        self.candidates = dict(live_readback_verified=True, trade_date=self.view["trade_date"],
            actions_run_id="11", source_admission_blob="adm", objective_groups=packets,
            admission=dict(industries=[g["python_top5"] for g in groups]), industry_health=health)

    def render(self):
        return report.render_report(self.view, self.notes, candidates=self.candidates, root=self.root)

    def test_frozen_and_ranked_orders_are_independent_and_inputs_unchanged(self):
        inputs = self.view, self.notes, self.candidates
        before = copy.deepcopy(inputs)
        body = self.render()
        self.assertEqual(inputs, before)
        self.assertEqual(body, self.render())
        self.assertIn("| 行业甲 S1 | 1. 股票3（000003）；2. 股票1（000001） | 股票1（000001），研究资格有效 | 9.50 元 | 结构修复 |", body)
        self.assertLess(body.index("行业甲｜S1结论"), body.index("行业乙｜S2结论"))
        self.assertIn("🟡 放缓 | 🟢 行业正常参与，较前次改善", body)
        tail = body.split("**跨行业 TOP1 次日买入优先级**")[1].splitlines()
        self.assertTrue(tail[-2].startswith("| 1 | 股票2（600002） | 行业乙 · 主题S2 |"))
        self.assertIn("**个股仅观察** | 000001证据｜换行 测试", tail[-1])

    def test_unranked_ties_multi_theme_and_pending(self):
        ranks = self.view["cross_industry_priority"]
        ranks["status"] = "OBSERVE_ONLY"
        for row in ranks["items"]:
            row.update(rank=1, watch_only=True)
        self.view["groups"][0]["source_themes"] = ["主题甲", "主题乙"]
        self.candidates["industry_health"]["S2"].update(status="PENDING", reason="样本不足")
        self._sync_health()
        body = self.render()
        self.assertIn("暂无合适买点，仅列观察顺序", body)
        self.assertEqual(body.count("| 1 | 股票"), 2)
        self.assertIn("行业甲 · 主题甲、主题乙", body)
        self.assertEqual(body.count("待评估 | 待评估（不可比较，样本不足）"), 2)
        ranks["status"] = "INSUFFICIENT"
        for row in ranks["items"]:
            row["rank"] = None
        self.assertEqual(self.render().count("| 暂无法排序 |"), 2)

    def _sync_health(self):
        path = self.root / "research/trend_handoff.json"
        up = json.loads(path.read_bytes())
        up["signals"][0]["industry_health"] = self.candidates["industry_health"]
        path.write_text(json.dumps(up), encoding="utf-8")
        self.view["source_blobs"]["industry_handoff_sha"] = report.views.blob(path.read_bytes())

    def test_no_replacement_or_price_for_ineligible_or_abstaining_group(self):
        self.view.pop("cross_industry_priority")
        self.view["monitoring_codes"] = ["600002"]
        self.notes.pop("priority")
        group = self.view["groups"][0]
        for status, label in [("EXCLUDED", "硬资格排除"), ("UNVERIFIED", "资格未核验"),
                              ("INCOMPLETE", "研究未完成"), ("NO_SELECTION", "弃权")]:
            locked = status in ("EXCLUDED", "UNVERIFIED")
            group.update(monitoring_eligible=False, candidate_status=status if locked else None,
                         selection_status="COMPLETE" if locked else status, top1_code="000001" if locked else None)
            body = self.render()
            self.assertIn("1. 股票3（000003）；2. 股票1（000001）", body)
            self.assertIn(("股票1（000001），" if locked else "| ") + label + " | — | — |", body)
            self.assertNotIn("跨行业 TOP1", body)
        self.view["monitoring_codes"] = []
        for group in self.view["groups"]:
            group.update(monitoring_eligible=False, candidate_status=None, selection_status="NO_SELECTION", top1_code=None)
            group["python_top5"].update(selected_codes=[], comparable_peer_count=2)
        self.assertEqual(self.render().count("无候选"), 2)

    def test_missing_view_uses_same_frozen_companies(self):
        expected = self.render()
        path = self.root / "data/low_risk/index.json"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"{}")
        self.view["source_blobs"]["frozen_company_index_sha"] = report.views.blob(path.read_bytes())
        rows = [[c["frozen_company"] for c in g["companies"]] for g in self.candidates["objective_groups"]]
        self.candidates = None
        with patch.object(report, "frozen_industry_rows", side_effect=rows):
            self.assertEqual(self.render(), expected)
        path.write_bytes(b"{}\n")
        with self.assertRaisesRegex(ValueError, "INDEX_MISMATCH"):
            self.render()

    def test_abstention_uses_locked_edge_and_reason_without_nominating_reference(self):
        self.view.pop("cross_industry_priority")
        self.view["monitoring_codes"] = ["600002"]
        self.notes.pop("priority")
        self.notes["industries"]["S1"] = {}
        group = self.view["groups"][0]
        group.update(monitoring_eligible=False, candidate_status=None, selection_status="NO_SELECTION",
                     top1_code=None, candidate=None, strongest_counter="当日回流强于同业。",
                     selection_reason="回流集中在一天，同业价格更强，难以区分。",
                     abstention=dict(basis="NO_CLEAR_EDGE", reference_code="000001", rival_code="000003"))
        body = self.render()
        self.assertIn("| 弃权 | — | — |", body)
        self.assertIn("行业甲｜弃权，难分高下** 股票1（000001）当日回流强于同业。回流集中在一天", body)
        self.assertNotIn("跨行业 TOP1", body)

    def test_health_falls_back_to_paired_handoff_only(self):
        expected = self.render()
        self.candidates["industry_health"].pop("S1")
        self.assertEqual(self.render(), expected)
        self.candidates["industry_health"]["S1"] = {"health": "高风险"}
        with self.assertRaisesRegex(ValueError, "HEALTH_MISMATCH"):
            self.render()
        (self.root / "research/trend_handoff.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "UPSTREAM_MISMATCH"):
            self.render()

    def test_wrong_binding_incomplete_text_or_missing_rank_cannot_publish_a_partial_table(self):
        for source, key, value in [(self.view, "live_readback_verified", False),
                (self.candidates, "source_admission_blob", "old"), (self.notes, "run_id", "old"),
                (self.notes, "priority", {}), (self.notes, "industries", {}),
                (self.view["cross_industry_priority"], "items", []),
                (self.notes["priority"]["600002"], "risk", " ")]:
            with self.subTest(key=key), patch.dict(source, {key: value}), self.assertRaises(ValueError):
                self.render()
