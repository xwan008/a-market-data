import copy
import unittest
from scripts.validate_trend_publication_pair import build_handoff, validate
from test_trend_industry_report import published


class PublicationPairTests(unittest.TestCase):
    def test_valid_pair(self):
        self.assertEqual(validate(*published()), [])

    def test_generated_handoff_matches_published_pair(self):
        r, h = published()
        original = copy.deepcopy(r)
        self.assertEqual(build_handoff(r), h)
        self.assertEqual(r, original)

    def test_generated_handoff_omits_mapping_note_and_rejects_legacy_field(self):
        r, h = published()
        self.assertTrue(all("mapping_note" not in signal for signal in h["signals"]))
        legacy = copy.deepcopy(h)
        legacy["signals"][0]["mapping_note"] = "仅交接说明，不参与任何下游判断"
        self.assertIn("mapping_note_not_supported",
                      " ".join(validate(r, legacy)))

    def test_generated_handoff_preserves_model_order_and_parent_observation(self):
        r, _ = published()
        r["trends"][0]["market_state"] = "观察"
        r["trends"][0], r["trends"][1] = r["trends"][1], r["trends"][0]
        for rank, theme in enumerate(r["trends"][:2], 1):
            theme["priority_rank"] = rank
        h = build_handoff(r)
        self.assertEqual([s["trend_name"] for s in h["signals"]],
                         [t["trend_name"] for t in r["trends"][:2]])
        self.assertEqual(h["signals"][1]["theme_market_state"], "观察")
        self.assertEqual(validate(r, h), [])

    def test_generated_handoff_empty_and_invalid_selection(self):
        r, _ = published()
        for theme in r["trends"]:
            theme["in_new_position_priority"] = False
            theme["priority_exclusion_reason"] = "本轮模型选择不交接，保留已确认行业继续研究"
        h = build_handoff(r)
        self.assertEqual(h["signals"], [])
        self.assertEqual(validate(r, h), [])
        pending = r["trends"][2]
        pending["in_new_position_priority"] = True
        h = build_handoff(r)
        self.assertTrue(any("industry_priority_ineligible" in e for e in validate(r, h)))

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
