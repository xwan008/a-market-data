"""Research-only unified entry shadow regression."""
import copy
import unittest
from scripts import trend_buy_engine as engine
from scripts import trend_buy_unified_shadow as shadow

DAY = "2026-12-02"

def fixture():
    c={"code":"600105","asof_price":10.2,"transmission":"SUPPORTED",
       "theme_link_verified":True,"market_state":"趋势确认"}
    s={"data_status":"verified","data_date":DAY,"history_points":180,
       "low_risk_eligible":True,"current_price":10.2,"ma20":10.0,"ma60":9.9,
       "trend_phase":"REACCELERATING","structure_type":"breakout",
       "breakout_confirmed":True,"breakout_level":10.0,
       "distance_to_ma20_pct":2.0,"chase_risk":"low",
       "first_effective_resistance":{"price":10.4,"date":"2026-11-30"}}
    review={"code":"600105","as_of_date":DAY,"phase":"REACCELERATING",
            "mode":"BREAKOUT","confirmation":"CONFIRMED","anchor_source":"breakout_level",
            "anchor_price":10.0,"entry_basis":"确认结构","failure_basis":"关口失效",
            "confirmation_condition":"已确认收盘","avoid_condition":"证据失效"}
    return c,s,review

def proposal(raw):
    return {"code":"600105","as_of_date":DAY,"range":raw,
            "price_basis":"completed_daily_bar","evidence_refs":["risk","daily"],
            "rationale":"合成测试区间","uncertainty":"次日未知","missing":[]}

def verify(c,s,r,raw):
    return shadow.verify(c,s,DAY,r,proposal(raw),{"risk","daily"})

class UnifiedShadowTest(unittest.TestCase):
    def test_old_price_only_wait_recomputed(self):
        c,s,r=fixture()
        old=engine.evaluate_candidate(c,s,DAY)
        self.assertEqual(old["wait_reason"],"WAIT_RISK_REWARD")
        pre=shadow.preflight(c,s,DAY,r)
        self.assertTrue(pre["eligible_shadow"])
        self.assertEqual(pre["limits"]["lower"],10.02)
        self.assertEqual(pre["limits"]["upper"],10.13)
        self.assertIsNone(pre["verified_zone"])
        out=verify(c,s,r,[10.03,10.12])
        self.assertTrue(out["eligible_shadow"])
        self.assertEqual(out["verified_zone"],[10.03,10.12])
        self.assertLess(out["verified_zone"][1],old["entry_zone"][0])
        self.assertGreaterEqual(out["reward_R"],1.5)
        self.assertTrue(out["not_buy_order"])
        self.assertEqual(engine.evaluate_candidate(c,s,DAY),old)

    def test_upper_clip(self):
        c,s,r=fixture()
        self.assertEqual(verify(c,s,r,[10.0311,10.3])["verified_zone"],[10.032,10.13])
        self.assertIsNone(verify(c,s,r,[10.01,10.12])["verified_zone"])
        self.assertIsNone(verify(c,s,r,[10.15,10.3])["verified_zone"])

    def test_hard_gates(self):
        for patch in ({"ma60":10.3},{"chase_risk":"high"},{"distance_to_ma20_pct":9},
                      {"trend_phase":"COOLING"},{"trend_phase":"REPAIRING"},
                      {"breakout_confirmed":False},{"data_date":"2026-12-01"},
                      {"low_risk_eligible":False}):
            c,s,r=fixture()
            s.update(patch)
            self.assertIsNone(verify(c,s,r,[10.03,10.12])["verified_zone"],patch)
        c,s,r=fixture()
        for patch in ({"market_state":"警戒防守"},{"theme_link_verified":False},
                      {"material_risk_unresolved":True},{"transmission":"NOT_SUPPORTED"},
                      {"transmission":"EARLY_EVIDENCE"}):
            self.assertIsNone(verify(c|patch,s,r,[10.03,10.12])["verified_zone"],patch)

    def test_frozen_anchor_agreement(self):
        c,s,r=fixture()
        for patch in ({"confirmation":"PENDING"},{"anchor_price":9.99},
                      {"as_of_date":"2026-12-01"}):
            self.assertFalse(verify(c,s,r|patch,[10.03,10.12])["eligible_shadow"])
        self.assertFalse(verify(c,s,None,[10.03,10.12])["eligible_shadow"])

    def test_unknown_reward(self):
        c,s,r=fixture()
        s.pop("first_effective_resistance")
        out=verify(c,s,r,[10.03,10.12])
        self.assertTrue(out["eligible_shadow"])
        self.assertIsNone(out["reward_R"])
        self.assertFalse(out["limits"]["overhead_verified"])

    def test_same_price_factory_for_confirmed_pullback(self):
        c,s,r=fixture()
        s.update(structure_type="pullback",current_day_low=9.98,previous_close=10.1,
                 higher_low=True,close_location_pct=70,
                 first_effective_resistance={"price":11,"date":"2026-11-30"})
        r.update(mode="PULLBACK",anchor_source="current_day_low",anchor_price=9.98)
        self.assertEqual(verify(c,s,r,[10.01,10.12])["verified_zone"],[10.01,10.12])

    def test_contract_and_immutability(self):
        c,s,r=fixture()
        before=copy.deepcopy((c,s,r))
        for raw in ([True,10.1],[10.2,10.1],[float("nan"),10.2],None):
            self.assertFalse(verify(c,s,r,raw)["eligible_shadow"])
        for patch in ({"alternate":[10,10.1]},{"as_of_date":"2026-12-03"},
                      {"evidence_refs":["future"]}):
            out=shadow.verify(c,s,DAY,r,proposal([10.03,10.12])|patch,{"risk","daily"})
            self.assertFalse(out["eligible_shadow"])
        verify(c,s,r,[10.03,10.12])
        self.assertEqual((c,s,r),before)

if __name__=="__main__":
    unittest.main()
