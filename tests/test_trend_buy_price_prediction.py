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
    def test_raw_features_and_market_reproduce_all_63(self):
        fixtures=Path(__file__).parent/"fixtures"
        rows=[]
        for n in (1,2):
            rows+=json.loads((fixtures/f"admid75_raw_bars_part{n}.json").read_text())["rows"]
        expected=json.loads((fixtures/"admid75_frozen_replay.json").read_text())["rows"]
        market_rows=json.loads((fixtures/"admid75_market_replay.json").read_text())["rows"]
        context={}
        for row in market_rows:
            value=prediction.market_features(row,row["trade_date"])
            self.assertIsNotNone(value)
            for got,want in zip(value,row["expected"]):
                self.assertAlmostEqual(got,want,places=10)
            context[row["trade_date"]]=value
        self.assertEqual(len(rows),len(expected))
        for row in rows:
            bars=[dict(zip(("date","open","high","low","close","volume"),b)) for b in row["bars"]]
            inputs=prediction.stock_features(bars,row["date"],row["close"])
            self.assertIsNotNone(inputs)
            self.assertAlmostEqual(inputs["atr"],row["atr"],places=10)
            features=inputs["features"]+context[row["date"]]
            want=next(x for x in expected if (x["code"],x["date"])==(row["code"],row["date"]))
            for got,expected_feature in zip(features,want["features"]):
                self.assertAlmostEqual(got,expected_feature,places=10)
            result=prediction.predict(row["code"],row["date"],inputs["close"],inputs["atr"],features)
            for got,price in zip(result["prediction_zone"],want["expected"]):
                self.assertAlmostEqual(got,price,places=10)
            self.assertIsNone(prediction.stock_features(bars+[dict(bars[-1],date="2099-01-01")],row["date"],row["close"]))
        self.assertIsNone(prediction.market_features(market_rows[0],"2099-01-01"))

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
