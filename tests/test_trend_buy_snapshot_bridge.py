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

def formal_result(available=True):
    from scripts import trend_buy_price_prediction as predictor
    pred=predictor.predict("600001",DAY,20 if available else None,.3,[0]*14)
    pred.update(market_source_blob="a"*40,history_source_blob="b"*40,
                model_source_blob=predictor.SOURCE_MODEL_BLOB,
                source_close=20 if available else None,source_atr=.3,source_features=[0]*14)
    row={"code":"600001","company_name":"合成","industry_code":"S630702",
         "industry_name":"示例行业","trend_name":"示例","market_state":"趋势确认",
         "trend_state":"T1","transmission":"SUPPORTED","research_falsifier":None,
         "current_price":20,"trend_phase":"COOLING","selection_reason":"合成",
         "strongest_counter":"合成","falsifier":"合成","prediction":pred}
    return {"schema_version":"trend_buy_result_v3","result_kind":"a_share_trend_buy_result",
            "status":"COMPLETE","mode":"FORMAL","production_eligible":True,
            "selection_policy":handoff.TOP1_POLICY,"run_id":"formal-test","trade_date":DAY,
            "eligible":[row],"excluded":[],"unverified":[],
            "top1_by_industry":[{"industry_code":"S630702","trend_name":"示例","items":[row]}],
            "top1_decisions":[{"industry_code":"S630702","top1_code":"600001",
                "selection_status":"COMPLETE","candidate_status":"ELIGIBLE",
                "monitoring_eligible":True,"candidate":row}]}

class CurrentBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"research").mkdir()
        self.put("trend_registry.json",{"trade_date":DAY})
        self.sector_sha=self.put("trend_handoff.json",{"trade_date":DAY,"signals":[{"industry_codes":["S630702"]}]})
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
        formal["fresh_mainline_provenance"]={"industry_handoff_sha":self.sector_sha}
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

    def test_forecast_is_display_only(self):
        import copy
        for available in (True,False):
            self.publish(formal_result(available))
            original=focus.baseline(DAY)
            for prediction in (None,{"prediction_zone":None},"unreadable",
                               {"prediction_zone":[1.0,2.0]},
                               {"prediction_zone":[1.0000000000000002,2.0]},
                               {"prediction_zone":[150.0,160.0]}):
                with self.subTest(available=available,prediction=prediction):
                    changed=copy.deepcopy(self.handoff)
                    changed["items"][0].pop("prediction",None)
                    if prediction is not None:
                        changed["items"][0]["prediction"]=prediction
                    sha=self.put("trend_buy_handoff.json",changed)
                    result=focus.baseline(DAY)
                    self.assertEqual(result,{**original,"buy_handoff_blob_sha":sha})
                    self.assertNotIn("prediction",json.dumps(result))
                    saved=json.loads((self.root/"research/trend_buy_handoff.json").read_text())
                    self.assertEqual(saved["items"],changed["items"])
                    # Consumer isolation must not loosen the producer's full validation.
                    with self.assertRaises(ValueError):
                        handoff.validate_items(changed)

    def test_upstream_revision_rejects_locked_old_buy_pair(self):
        # A registry-only edit must not invalidate the unchanged handoff.
        self.put("trend_registry.json",{"trade_date":DAY,"corrected":True})
        self.assertEqual(focus.baseline(DAY)["symbols"],["sh600001"])
        self.sector_sha=self.put("trend_handoff.json",{"trade_date":DAY,"signals":[{"industry_codes":["S999999"]}]})
        with self.assertRaisesRegex(ValueError,"BASELINE_BUY_UPSTREAM_VERSION_MISMATCH"):
            focus.baseline(DAY)
        self.assertEqual(focus.wrapped(lambda:focus.baseline(DAY))["status"],"failed")
        # A freshly paired result for the revised source restores the baseline.
        revised=formal_result()
        revised["eligible"][0]["industry_code"]="S999999"
        revised["top1_by_industry"][0]["industry_code"]="S999999"
        revised["top1_decisions"][0]["industry_code"]="S999999"
        self.publish(revised)
        self.assertEqual(focus.baseline(DAY)["scope_status"],"TOP1_AVAILABLE")

    def test_missing_upstream_provenance_rejected(self):
        self.formal.pop("fresh_mainline_provenance")
        sha=self.put("trend_buy_formal_result.json",self.formal)
        self.put("trend_buy_handoff.json",{**self.handoff,"source_formal_blob_sha":sha})
        with self.assertRaisesRegex(ValueError,"BASELINE_BUY_UPSTREAM_VERSION_MISMATCH"):
            focus.baseline(DAY)

    def test_changed_formal_blob_rejected(self):
        self.put("trend_buy_formal_result.json",{**self.formal,"unpublished_note":"changed"})
        with self.assertRaisesRegex(ValueError,"BASELINE_BUY_PAIR"):
            focus.baseline(DAY)

    def test_changed_identity_rejected(self):
        for items in ([],[self.handoff["items"][0]]*2,
                      [{**self.handoff["items"][0],"code":"600002"}],
                      [{**self.handoff["items"][0],"industry_code":"S999999"}]):
            self.put("trend_buy_handoff.json",{**self.handoff,"items":items})
            with self.assertRaisesRegex(ValueError,"BASELINE_TOP1_SCOPE"):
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
        old={**self.formal,"schema_version":"trend_buy_result_v2"}
        sha=self.put("trend_buy_formal_result.json",old)
        self.put("trend_buy_handoff.json",{**self.handoff,"source_formal_blob_sha":sha})
        with self.assertRaisesRegex(ValueError,"BASELINE_BUY_PAIR"):
            focus.baseline(DAY)

    def test_unqualified_top1_cannot_enter_current_scope(self):
        self.formal["top1_decisions"][0]["monitoring_eligible"]=False
        sha=self.put("trend_buy_formal_result.json",self.formal)
        self.put("trend_buy_handoff.json",{**self.handoff,"source_formal_blob_sha":sha})
        with self.assertRaisesRegex(ValueError,"BASELINE_TOP1_SCOPE"):
            focus.baseline(DAY)

    def test_industry_name_is_optional_context(self):
        self.formal["eligible"][0]["industry_name"]=None
        self.publish(self.formal)
        self.assertEqual(focus.baseline(DAY)["industries"],{"sh600001":None})

if __name__=="__main__":
    unittest.main()
