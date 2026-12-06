import json
import unittest
from pathlib import Path
from scripts import trend_buy_price_prediction as prediction

class PricePredictionTest(unittest.TestCase):
    def test_exact_archived_price_bands(self):
        data = json.loads((Path(__file__).parent/"fixtures/admid75_frozen_replay.json").read_text())
        self.assertEqual(data["source_model_blob"], prediction.SOURCE_MODEL_BLOB)
        self.assertEqual(len(data["rows"]),63)
        for x in data["rows"]:
            out = prediction.predict(x["code"],x["date"],x["close"],x["atr"],x["features"])
            self.assertEqual(out["prediction_status"],"AVAILABLE")
            self.assertTrue(out["not_buy_order"])
            for got,want in zip(out["prediction_zone"],x["expected"]):
                self.assertAlmostEqual(got,want,places=10)
            self.assertFalse(set(out)&{"status","risk_status","entry_zone","invalidation_price","upside_to_resistance_R"})
    def test_missing_no_fabrication(self):
        for f in (None,[],[0]*13,[0]*13+[float("nan")],[0]*13+[True]):
            result=prediction.predict("600000","2026-12-04",10,.3,f)
            self.assertEqual(result["prediction_status"],"UNAVAILABLE")
            self.assertIsNone(result["prediction_zone"])
        self.assertIsNone(prediction.predict("600000","2026-12-04",10,0,[0]*14)["prediction_zone"])
    def test_identity(self):
        for code,day in (("bad","2026-12-04"),("600000","2026-13-99")):
            with self.assertRaises(ValueError):
                prediction.predict(code,day,10,.3,[0]*14)

if __name__=="__main__":
    unittest.main()
