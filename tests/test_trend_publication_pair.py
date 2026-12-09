import copy
import unittest
from scripts.validate_trend_publication_pair import validate
from test_trend_industry_report import published


class PublicationPairTests(unittest.TestCase):
    def test_valid_pair(self):
        self.assertEqual(validate(*published()), [])

    def test_schema_scan_and_cutover_rejected(self):
        for key, value, expected in [
                ("schema_version", 1, "schema_version_mismatch"),
                ("status", "INCOMPLETE", "registry_not_complete")]:
            r, h = published()
            r[key] = value
            self.assertIn(expected, validate(r, h))
        r, h = published()
        r["scan_audit"]["full_market_scan_completed"] = False
        self.assertIn("full_market_scan_incomplete", validate(r, h))
        r, h = published()
        r["scan_audit"]["state_migration_gate"]["mode"] = "v2_cutover"
        self.assertIn("migration_gate_missing", validate(r, h))

    def test_missing_contract_and_old_date_rejected(self):
        r, h = published()
        r["scan_audit"].pop("sw3_lifecycle_contract")
        self.assertIn("sw3_contract_required", validate(r, h))
        h["trade_date"] = "2026-12-07"
        self.assertIn("trade_date_mismatch", validate(r, h))

    def test_parent_observation_can_route_confirmed_child(self):
        r, h = published()
        r["trends"][0]["market_state"] = h["signals"][0]["theme_market_state"] = "观察"
        self.assertEqual(validate(r, h), [])
        h["signals"][0]["market_state"] = "观察"
        self.assertTrue(validate(r, h))

    def test_confirmed_routes_must_match_identity_order_and_provenance(self):
        for field, value in [
                ("rank", 8), ("industry_codes", ["S999999"]),
                ("industry_names", ["错误"]), ("industry_display_names", ["错误"]),
                ("industry_lifecycles", []), ("theme_market_state", "观察")]:
            with self.subTest(field=field):
                r, h = published()
                h["signals"][0][field] = value
                self.assertTrue(validate(r, h))
        r, h = published()
        r["trends"][0]["lifecycle_status"] = "已失效"
        self.assertIn("nontracking_persisted", validate(r, h))

    def test_zero_routes_and_no_silent_suppression(self):
        r, h = published()
        h["signals"] = []
        self.assertIn("priority_names_or_order_mismatch", validate(r, h))
        for t in r["trends"]:
            t["in_new_position_priority"] = False
        self.assertTrue(any("industry_priority_exclusion_unexplained" in x for x in validate(r, h)))
        for t in r["trends"]:
            t["priority_exclusion_reason"] = "本轮无新仓优先方向，独立研究后保留已确认行业"
        self.assertEqual(validate(r, h), [])

    def test_pending_or_unrelated_industry_not_routed(self):
        r, h = published()
        t = r["trends"][0]
        row = t["industry_assessments"][0]
        row["industry_lifecycle"]["episodes"][-1]["d123_decision"] = "PENDING"
        self.assertTrue(any("industry_priority_ineligible" in x for x in validate(r, h)))
        r, h = published()
        r["trends"][0]["industry_assessments"][0]["benefit_level"] = "RELATED"
        self.assertTrue(any("industry_priority_ineligible" in x for x in validate(r, h)))


if __name__ == "__main__":
    unittest.main()
