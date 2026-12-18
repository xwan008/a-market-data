"""Lightweight dynamic pre-screen. No business research and no per-stock K-line reads."""
import importlib.util
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("dynamic_prescreen", ROOT/"scripts"/"build_trend_buy_manual_research.py")
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

DAY="2026-10-09"

def technical(**changes):
    base={"data_status":"verified","data_date":DAY,"history_points":180,
          "low_risk_eligible":True,"current_price":10.0,
          "ma20":9.8,"ma60":10.1,"trend_phase":"REPAIRING",
          "phase_evidence":{"fresh_break":True,"prior_5d_high":10.35},
          "prescreen_price_quality":0.5,
          "support_invalidation":9.4,
          "higher_low":False,"volume_ratio_1d_vs_20d":2.1,
          "volume_ratio_5d_vs_20d":1.7,
          "close_location_pct":90,
          "relative_strength_20d_vs_market_pct":4,
          "chase_risk":"low"}
    base.update(changes)
    return base

class PreScreenTests(unittest.TestCase):
    def test_repair_below_ma60_keeps_research_right(self):
        score, reason=mod.compact_opportunity(technical(),DAY)
        self.assertIsNone(reason)
        self.assertEqual(score["trend_phase"],"REPAIRING")
        self.assertAlmostEqual(score["price_structure_score"],.65*.8+.35*.5)
        self.assertEqual(set(score),{"trend_phase","price_structure_score","reference_is_not_buy_signal"})
        self.assertTrue(score["reference_is_not_buy_signal"])

    def test_smooth_component_preserves_small_differences(self):
        a,_=mod.compact_opportunity(technical(prescreen_price_quality=.50001),DAY)
        b,_=mod.compact_opportunity(technical(prescreen_price_quality=.50002),DAY)
        self.assertAlmostEqual(b["price_structure_score"]-a["price_structure_score"],.0000035)
        for bad in (None, True, float("nan"), -0.1, 1.01):
            self.assertEqual(mod.compact_opportunity(technical(prescreen_price_quality=bad),DAY),
                             (None, "PRICE_STRUCTURE_UNVERIFIED"))

    def test_cooling_leader_lacks_entry_priority_evidence(self):
        score, reason=mod.compact_opportunity(technical(trend_phase="COOLING"),DAY)
        self.assertIsNone(score)
        self.assertEqual(reason,"NEW_ENTRY_COOLING")

    def test_invalid_history_or_date_fails_closed(self):
        for kw in ({"data_date":"2026-10-08"},{"history_points":60},
                   {"data_status":"unavailable"}):
            score, reason=mod.compact_opportunity(technical(**kw),DAY)
            self.assertIsNone(score)
            self.assertEqual(reason,"PRICE_STRUCTURE_UNVERIFIED")

    def test_unused_proxy_inputs_do_not_change_entry_priority_or_structure(self):
        a,reason=mod.compact_opportunity(technical(),DAY)
        self.assertIsNone(reason)
        for changes in ({"higher_low":True,"phase_evidence":{"fresh_break":False}},
                        {"support_invalidation":None},
                        {"chase_risk":"high"},
                        {"volume_ratio_1d_vs_20d":None,"volume_ratio_5d_vs_20d":None,
                         "relative_strength_20d_vs_market_pct":None}):
            b,reason=mod.compact_opportunity(technical(**changes),DAY)
            self.assertIsNone(reason)
            self.assertEqual(a,b)
        self.assertEqual(set(a),{"trend_phase","price_structure_score","reference_is_not_buy_signal"})


if __name__=="__main__":
    unittest.main()
