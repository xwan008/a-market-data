"""Offline publication tests with synthetic decisions and no persistent report."""
import copy
from datetime import datetime
import json
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, "scripts")
import intraday_light_recheck as check
from render_intraday_report import render_report

A, B = "sz000001", "sh600000"
DAY = "2026-01-05"


def notices(text):
    return [json.loads(x) for x in re.findall(r"触价监听｜.*? `([^`]+)`", text)]


def inputs(slot="09:37"):
    at = f"{DAY}T{slot}:00+08:00"
    snapshot = dict(slot=at, trade_date=DAY, run_id="123-1", stocks={},
                    baseline={"data": {"symbols": [A, B]}})
    draft = dict(status="PASS", run_id="123-1", asof=slot, age="26 秒", scan_at=slot,
                 focus="无新增动作。", candidates_verified=True, market_note="分化。", cards={})
    review = dict(slot=at, run_id="123-1", reviews={})
    for symbol, name in [(A, "样例甲"), (B, "样例乙")]:
        quote = dict(symbol=symbol, name=name, price=10, prev_close=10, quote_at=at, quality="LIVE")
        snapshot["stocks"][symbol] = dict(core_gate="CORE_VALID",
            metrics={"turnover_alignment": {"quote_source": "tencent"}},
            components={"tencent_quote": {"data": quote}, "minute": {"data": {"points": []}}})
        review["reviews"][symbol] = dict(status="CHECKED", price=10.1, quote_at=at)
        draft["cards"][symbol] = dict(advice="等待", new=False, reason="等待确认", change="未变",
            evidence={key: ["待核", "短句 | 换行\n测试"] for key in ("量能", "趋势", "板块共振", "资金")},
            levels=[["观察位", "10.00", "仍待确认"]], entry_note="条件待核", continuity="无触发")
    if slot == "09:37":
        draft["cards"][A]["watch"] = "SKIP"
    draft["cards"][B]["advice"] = "持有"
    with patch.object(check.market, "now", return_value=datetime.fromisoformat(at)):
        final = check.finalize(review, [A, B])
    return snapshot, {A: "TOP1", B: "HOLDING"}, draft, final, {}


class PrivateReportTest(unittest.TestCase):
    def test_same_tables_in_all_slots_including_partial_close(self):
        for slot in check.market.SLOTS:
            with self.subTest(slot=slot):
                args = inputs(slot)
                if slot == "14:27":
                    args[2].update(status="PARTIAL", warning="延迟快照", diagnosis="板块家数异步")
                before = copy.deepcopy(args)
                text = render_report(*args)
                self.assertEqual(args, before)
                self.assertTrue(text.startswith("# 盘中研判｜" + slot))
                self.assertEqual(re.findall(r"^## (.*)$", text, re.M),
                    ["决策总览", "市场环境", "个股研判"] + (["运行诊断"] if slot == "14:27" else []))
                self.assertEqual(text.count("| 标的 | 身份 | 当前建议 | 本轮变化 |"), 1)
                self.assertEqual(text.count("\n---\n"), 1)
                for token in ("\n### ", "| 维度 | 判断 | 关键证据 |", "| 类型 | 价格 | 触发条件 |",
                              "**较上轮变化**", "10.10 元（+1.00%）", "`123-1`"):
                    self.assertEqual(text.count(token), 2)
                self.assertEqual(text.count("短句 ｜ 换行 测试"), 8)
                self.assertLess(text.index("| 趋势 |"), text.index("| 量能 |"))
                self.assertEqual(len(notices(text)), int(slot == "09:37"))

    def test_watch_uses_only_frozen_price_entry_and_excludes_overlapping_holding(self):
        snapshot, roster, draft, final, pricing = inputs()
        pricing[A] = check.price_entry(snapshot["stocks"][A], lower=[(">=", "prev_close")],
                                       upper=("<=", ("上沿", 10.20)), cap=("<=", ("上限", 10.10)),
                                       invalid=("失效", 9.80))
        for advice, state in [("等待", "CONDITIONAL"), ("买入", "CONFIRMED")]:
            with self.subTest(state=state):
                draft["cards"][A].update(advice=advice, watch=state)
                final["reviews"][A]["in_entry"] = True
                text = render_report(snapshot, roster, draft, final, pricing)
                self.assertIn("**10.00–10.10 元**", text)
                self.assertEqual(notices(text), [dict(date=DAY, slot="09:37", source_run_id="123-1",
                    code="000001", status=state, range=[10.00, 10.10], invalid=9.80)])
        final["reviews"][A]["in_entry"] = False
        with self.assertRaisesRegex(ValueError, "BUY_UNVERIFIED"):
            render_report(snapshot, roster, draft, final, pricing)

    def test_unverified_preserves_original_quote_and_no_trigger(self):
        args = inputs()
        args[2].update(status="PARTIAL", diagnosis="分时复核不可用")
        args[3]["reviews"][A]["status"] = "MINUTE_UNVERIFIED"
        text = render_report(*args)
        self.assertIn("10.00 元（+0.00%）", text)
        self.assertIn("原快照，复核未通过", text)
        self.assertIn("无可监听标的", text)
        self.assertIsNone(notices(text)[0]["range"])
        self.assertIsNone(notices(text)[0]["invalid"])
        args[2]["cards"][A]["watch"] = "CONDITIONAL"
        with self.assertRaisesRegex(ValueError, "WATCH_UNVERIFIED"):
            render_report(*args)

    def test_isolated_failure_does_not_remove_other_card(self):
        args = inputs()
        args[0]["stocks"][A]["core_gate"] = "SUSPENDED"
        args[2].update(status="PARTIAL", diagnosis="停牌")
        args[2]["cards"][A] = dict(blocked="停牌", name="样例甲")
        text = render_report(*args)
        self.assertEqual(notices(text)[0]["status"], "SKIP")
        self.assertEqual(text.count("| 维度 |"), 1)
        self.assertIn("### 样例乙 600000｜已核实持仓", text)
        self.assertNotIn("入场区间", text)

    def test_only_holdings_when_candidate_source_fails(self):
        snapshot, _, draft, final, _ = inputs()
        snapshot["baseline"] = {"status": "failed"}
        draft["cards"].pop(A)
        draft.update(candidates_verified=False, status="PARTIAL", diagnosis="候选来源不可用")
        text = render_report(snapshot, {B: "HOLDING"}, draft, final, {})
        self.assertEqual(notices(text), [])
        self.assertNotIn("无可监听标的", text)
        self.assertIn("已核实持仓", text)

    def test_no_decisions_for_all_suspended_and_no_synthetic_trigger(self):
        snapshot, roster, draft, _, _ = inputs()
        for symbol in roster:
            snapshot["stocks"][symbol]["core_gate"] = "SUSPENDED"
            draft["cards"][symbol] = {"blocked": "停牌"}
        draft.update(status="FAIL", focus="均停牌", diagnosis="无可研判标的")
        text = render_report(snapshot, roster, draft, None, {})
        self.assertNotIn("触发条件", text)
        self.assertEqual([n["status"] for n in notices(text)], ["SKIP"])

    def test_missing_card_stale_result_and_incomplete_evidence_are_rejected(self):
        for edit in (lambda r: r[2]["cards"].pop(A), lambda r: r[3].update(run_id="other"),
                     lambda r: r[3].update(slot="other"), lambda r: r[2].update(candidates_verified=False),
                     lambda r: r[2]["cards"][A]["evidence"].update(资金="待核"),
                     lambda r: r[2]["cards"][A]["evidence"].pop("资金")):
            args = inputs()
            edit(args)
            with self.assertRaises((KeyError, ValueError)):
                render_report(*args)

    def test_unavailable_recheck_unknown_identity_and_empty_round(self):
        snapshot, roster, draft, _, _ = inputs()
        roster[A] = "UNKNOWN"
        draft["cards"][A]["advice"] = "观察"
        draft.update(status="PARTIAL", diagnosis="复核不可用")
        text = render_report(snapshot, roster, draft, None, {})
        self.assertEqual(text.count("原快照"), 2)
        self.assertNotIn("入场区间", text)
        self.assertEqual(notices(text)[0]["status"], "SKIP")
        draft.update(status="FAIL", diagnosis="DATA_STALE")
        stopped = render_report(snapshot, roster, draft, None, {})
        self.assertIn("DATA_STALE", stopped)
        self.assertNotIn("触价监听", stopped)
        snapshot.update(status="NO_TARGETS", stocks={})
        draft.update(status="PASS", cards={})
        empty = render_report(snapshot, {}, draft, None, {})
        self.assertIn("无监测标的", empty)
        self.assertNotIn("个股研判", empty)


if __name__ == "__main__":
    unittest.main()
