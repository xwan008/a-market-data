"""Verify the current intraday collector reads only the actual formal TOP1 projection."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import intraday_focus_trial as focus
import trend_buy_handoff as handoff

DAY="2026-11-27"

def formal_result():
    row={"code":"600001","company_name":"合成","trend_name":"示例",
         "industry_code":"S630702","industry_name":"示例行业","status":"READY",
         "wait_reason":None,"market_state":"趋势确认","trend_state":"T1",
         "setup_type":"BREAKOUT","entry_zone":[20.1,20.4],"max_entry_price":20.4,
         "invalidation_price":19.6,"invalidation_rule":"结构失效",
         "entry_trigger":"突破确认","initial_risk_pct":4,"exit_plan":{"failed_setup":"exit"}}
    return {"schema_version":"trend_buy_result_v2","status":"COMPLETE","production_eligible":True,
            "selection_policy":handoff.TOP1_POLICY,"run_id":"formal-test","trade_date":DAY,
            "ready":[row],"wait":[],"top1_by_industry":[{"industry_code":"S630702","trend_name":"示例",
                "items":[{"code":"600001"}]}],
            "top1_decisions":[{"industry_code":"S630702","top1_code":"600001","risk_status":"READY"}]}

class CurrentBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"research").mkdir()
        self.put("trend_registry.json",{"trade_date":DAY})
        self.put("trend_handoff.json",{"trade_date":DAY,"signals":[{}]})
        self.formal=formal_result()
        self.publish(self.formal)
        self.enter=patch.object(focus,"ROOT",self.root)
        self.enter.start()
        self.addCleanup(self.enter.stop)
        # Separate sector-pair contract has its own tests; use actual TOP1 projection here.
        self.pair=patch.object(focus,"validate_pair",return_value=[])
        self.pair.start()
        self.addCleanup(self.pair.stop)

    def put(self,name,value):
        payload=json.dumps(value,ensure_ascii=False).encode()
        (self.root/"research"/name).write_bytes(payload)
        return hashlib.sha1(b"blob "+str(len(payload)).encode()+b"\0"+payload).hexdigest()

    def publish(self,formal):
        sha=self.put("trend_buy_formal_result.json",formal)
        self.handoff=handoff.project(formal,sha,shadow=False)
        self.put("trend_buy_handoff.json",self.handoff)

    def test_current_top1_is_read_by_actual_collector(self):
        result=focus.baseline(DAY)
        self.assertEqual(result["scope_status"],"TOP1_AVAILABLE")
        self.assertEqual(result["symbols"],["sh600001"])
        self.assertEqual(result["industries"],{"sh600001":"示例行业"})
        self.assertEqual(result["run_id"],"formal-test")
        self.assertEqual(result["formal_result_blob_sha"],self.handoff["source_formal_blob_sha"])

    def test_v3_forecast_is_not_an_intraday_input(self):
        from scripts import trend_buy_price_prediction as predictor
        for available in (True,False):
            pred=predictor.predict("600001",DAY,20 if available else None,.3,[0]*14)
            pred.update(market_source_blob="a"*40,history_source_blob="b"*40,
                        model_source_blob=predictor.SOURCE_MODEL_BLOB,
                        source_close=20 if available else None,source_atr=.3,source_features=[0]*14)
            row={"code":"600001","company_name":"合成","industry_code":"S630702",
                 "industry_name":"示例行业","trend_name":"示例","market_state":"趋势确认",
                 "trend_state":"T1","transmission":"SUPPORTED","research_falsifier":None,
                 "current_price":20,"trend_phase":"COOLING","selection_reason":"合成",
                 "strongest_counter":"合成","falsifier":"合成","prediction":pred}
            f={"schema_version":"trend_buy_result_v3","status":"COMPLETE","production_eligible":True,
               "selection_policy":handoff.TOP1_POLICY,"run_id":"formal-test","trade_date":DAY,
               "eligible":[row],"excluded":[],"unverified":[],
               "top1_by_industry":[{"industry_code":"S630702","trend_name":"示例","items":[row]}],
               "top1_decisions":[{"industry_code":"S630702","top1_code":"600001",
                  "selection_status":"COMPLETE","candidate_status":"ELIGIBLE","monitoring_eligible":True,"candidate":row}]}
            self.publish(f)
            result=focus.baseline(DAY)
            self.assertEqual(result["symbols"],["sh600001"])
            self.assertNotIn("prediction",result)
            self.assertNotIn("entry_zone",result)

    def test_changed_formal_blob_rejected(self):
        self.put("trend_buy_formal_result.json",{**self.formal,"unpublished_note":"changed"})
        with self.assertRaisesRegex(ValueError,"BASELINE_BUY_PAIR"):
            focus.baseline(DAY)

    def test_changed_trade_plan_rejected(self):
        self.handoff["items"][0]["entry_zone"]=[20.2,20.4]
        self.put("trend_buy_handoff.json",self.handoff)
        with self.assertRaisesRegex(ValueError,"BASELINE_BUY_PAIR"):
            focus.baseline(DAY)

    def test_missing_handoff_rejected(self):
        (self.root/"research/trend_buy_handoff.json").unlink()
        with self.assertRaises(FileNotFoundError):
            focus.baseline(DAY)

    def test_stale_or_shadow_handoff_rejected(self):
        for changed in ({"trade_date":"2026-11-26"},{"shadow":True}):
            self.put("trend_buy_handoff.json",{**self.handoff,**changed})
            with self.assertRaisesRegex(ValueError,"BASELINE_BUY_DATE_OR_MODE"):
                focus.baseline(DAY)

    def test_legacy_formal_cannot_enter_current_collector(self):
        old={k:v for k,v in self.formal.items() if k not in ("selection_policy","top1_by_industry","top1_decisions")}
        old["top5_by_theme"]=[{"trend_name":"示例","items":[{"code":"600001"}]}]
        self.put("trend_buy_formal_result.json",old)
        with self.assertRaisesRegex(ValueError,"LEGACY_TOP5_FORMAL_DISABLED"):
            focus.baseline(DAY)

    def test_wait_uses_same_current_candidate_scope(self):
        row=self.formal["ready"].pop()
        row.update(status="WAIT",wait_reason="WAIT_BREAKOUT")
        self.formal["wait"]=[row]
        self.formal["top1_decisions"][0]["risk_status"]="WAIT"
        self.publish(self.formal)
        self.assertEqual(focus.baseline(DAY)["symbols"],["sh600001"])

if __name__=="__main__":
    unittest.main()
