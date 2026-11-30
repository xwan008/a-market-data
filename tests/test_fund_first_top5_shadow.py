import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fund_first_top5_shadow as shadow
import freeze_trend_buy_fund_flow as flow


class ShadowTests(unittest.TestCase):
    def setUp(self):
        self.entries = [{"code": str(i), "name": str(i), "leader_channel_score": .5,
                         "entry_channel_score": .9 if i < 5 else 0,
                         "entry_channel_eligible": i < 5} for i in range(6)]
        self.stocks = {}
        for i in range(6):
            daily = [{"main_net_cny": i, "amount_cny": 100} for _ in range(20)]
            self.stocks[str(i)] = {"daily": daily, "windows": flow.metrics(daily)}
        self.a = [str(i) for i in range(5)]

    def test_rank_and_no_quota(self):
        result = shadow.compare(self.entries, self.stocks, self.a)
        self.assertEqual(result["status"], "OBSERVATION_ONLY")
        self.assertEqual(result["A"], self.a)
        self.assertEqual(result["C"][0], "5")
        self.assertIn("5", result["C_new"])
        self.assertEqual(len(result["B"]), 5)
        self.assertEqual(len(result["C"]), 5)

    def test_missing_peer_blocks(self):
        del self.stocks["5"]
        self.assertEqual(shadow.compare(self.entries, self.stocks, self.a)["status"], "BLOCKED_SCOPE")

    def test_incomplete_20_day_blocks(self):
        self.stocks["5"]["daily"].pop()
        self.assertEqual(shadow.compare(self.entries, self.stocks, self.a)["status"], "BLOCKED_20D_COVERAGE")


if __name__ == "__main__":
    unittest.main()
