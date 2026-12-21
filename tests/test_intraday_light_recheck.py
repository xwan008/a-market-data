"""Offline quote transport fixtures for the private publication check."""
import copy
from datetime import datetime, timedelta
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, "scripts")
import intraday_light_recheck as check

A, B = "sh600000", "sz000001"
NOW = datetime.fromisoformat("2026-12-21T10:42:10+08:00")


def stock(source="tencent"):
    base = dict(status="VERIFIED", quote_source=source, quote_at="2026-12-21T10:39:00+08:00",
                quote_volume_shares=1000000, quote_amount_cny=10000000)
    return dict(core_gate="CORE_VALID", metrics=dict(turnover_alignment=base,
                window_volume_lots={"5": 500}), components={
                    source + "_quote": {"data": dict(price=10, prev_close=10)}})


def quote(symbol, price=10.1, lots=10300, time="104200"):
    fields = [""] * 41
    fields[2:6] = [symbol[2:], str(price), "10", "10"]
    fields[30] = "20261221" + time
    fields[33:38] = ["11", "9", "", str(lots), str(lots // 10)]
    return 'v_' + symbol + '="' + '~'.join(fields) + '";'


class RecheckTests(unittest.TestCase):
    def setUp(self):
        self.frame = dict(run_id="run", mode="FORMAL", slot="2026-12-21T10:37:00+08:00",
                          stocks={A: stock(), B: stock()})
        self.clock = self.enterContext(patch.object(check.market, "now", return_value=NOW))
        self.get = self.enterContext(patch.object(check.market, "get",
                                     return_value=(quote(A) + quote(B), NOW)))
        self.minute = self.enterContext(patch.object(check.market, "minute"))
        self.minute.return_value = dict(quality="LIVE", trade_date="2026-12-21",
            points=[dict(time=str(t), price=10) for t in range(1036, 1043)])

    def run_check(self, plans):
        return check.recheck(self.frame, plans)["reviews"]

    def test_one_batch_frozen_bounds_and_no_minute(self):
        plans = {B: {"entry": [10, 10.2, 10.09]}, A: {"entry": [10, 10.1, 10.1]}}
        before = copy.deepcopy((self.frame, plans))
        rows = self.run_check(plans)
        self.get.assert_called_once_with("https://qt.gtimg.cn/q=sh600000,sz000001", "gb18030")
        self.minute.assert_not_called()
        self.assertEqual((self.frame, plans), before)
        self.assertTrue(rows[A]["in_entry"])
        self.assertFalse(rows[B]["in_entry"])
        self.assertEqual(rows[A]["vwap"], 10)
        self.assertEqual(rows[A]["delta_shares"], 30000)
        self.assertEqual(rows[A]["shares_per_minute"], 10000)
        self.assertEqual(rows[A]["previous_5m_shares_per_minute"], 10000)

    def test_only_adverse_move_gets_completed_minutes(self):
        self.get.return_value = quote(A, 9.9, 10600) + quote(B, 9.9), NOW
        rows = self.run_check({A: {}, B: {}})
        self.minute.assert_called_once_with(A)
        self.assertEqual(rows[A]["minute_reason"], "PRICE_VOLUME_DIVERGENCE")
        self.assertEqual([p["time"] for p in rows[A]["points"]], ["1039", "1040", "1041"])
        self.assertNotIn("points", rows[B])

    def test_continuous_condition_is_local_and_gap_is_not_confirmation(self):
        self.minute.return_value["points"].pop(-3)
        rows = self.run_check({A: {"minutes": 3}, B: {}})
        self.minute.assert_called_once_with(A)
        self.assertEqual(rows[A]["status"], "MINUTE_UNVERIFIED")
        self.assertEqual(rows[B]["status"], "CHECKED")

    def test_no_new_quote_or_reversed_volume(self):
        self.get.return_value = quote(A, time="103900") + quote(B, lots=9900), NOW
        for row in self.run_check({A: {}, B: {}}).values():
            self.assertEqual(row["status"], "UNVERIFIED")
        self.minute.assert_not_called()

    def test_bad_symbol_does_not_break_batch_or_extend_scope(self):
        self.get.return_value = quote(B), NOW
        self.frame["stocks"]["sh600003"] = dict(core_gate="SUSPENDED")
        rows = self.run_check({A: {}, B: {}, "sh600003": {}, "sz000002": {}})
        self.assertEqual(self.get.call_args.args[0], "https://qt.gtimg.cn/q=sh600000,sz000001")
        self.assertEqual([s for s, r in rows.items() if r["status"] == "CHECKED"], [B])

    def test_sina_baseline_stays_in_shares_and_yuan(self):
        self.frame["stocks"][A] = stock("sina")
        fields = [""] * 33
        fields[1:6] = ["10", "10", "10.1", "11", "9"]
        fields[8:10] = ["1030000", "10300000"]
        fields[30:32] = ["2026-12-21", "10:42:00"]
        self.get.return_value = 'hq_str_' + A + '="' + ','.join(fields) + '";', NOW
        row = self.run_check({A: {}})[A]
        self.assertEqual(row["vwap"], 10)
        self.assertEqual(row["delta_shares"], 30000)
        self.assertIn("hq.sinajs.cn", self.get.call_args.args[0])

    def test_quote_expires_during_minute_check(self):
        self.clock.side_effect = [NOW, NOW + timedelta(seconds=60)]
        row = self.run_check({A: {"minutes": 3}})[A]
        self.assertEqual(row["reason"], "QUOTE_EXPIRED")

    def test_network_failure_keeps_no_stale_price(self):
        self.get.side_effect = RuntimeError("unavailable")
        row = self.run_check({A: {}})[A]
        self.assertEqual(row["status"], "UNVERIFIED")
        self.assertNotIn("price", row)

    def test_wrong_slot_does_not_query(self):
        self.frame["slot"] = "2026-12-21T09:37:00+08:00"
        with self.assertRaises(ValueError):
            self.run_check({A: {}})
        self.get.assert_not_called()
