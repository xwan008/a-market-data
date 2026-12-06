import unittest
from scripts.trend_buy_entry_assessment import hypothetical_risk_window


class HypotheticalRiskWindowTest(unittest.TestCase):
    def test_verified_overhead(self):
        self.assertEqual(hypothetical_risk_window([93.867, 96.022], 93.212, 97.2),
                         [93.867, 94.807])

    def test_missing_overhead(self):
        self.assertIsNone(hypothetical_risk_window([10, 11], 9.9, None))

    def test_no_overlap(self):
        self.assertIsNone(hypothetical_risk_window([10, 11], 9.9, 10.01))

    def test_risk_cap(self):
        self.assertEqual(hypothetical_risk_window([10, 11], 9.5, 30),
                         [10.0, 10.106])

    def test_valid_original_zone_unchanged(self):
        self.assertEqual(hypothetical_risk_window([266.432, 272.547], 264.57, 380),
                         [266.432, 272.547])

    def test_invalid_geometry(self):
        for zone, stop, target in [([10, 11], 10, 30), ([11, 10], 9, 30),
                                   ([10, 11], float("inf"), 30), ([10, 11], 9, True)]:
            self.assertIsNone(hypothetical_risk_window(zone, stop, target))


if __name__ == "__main__":
    unittest.main()
