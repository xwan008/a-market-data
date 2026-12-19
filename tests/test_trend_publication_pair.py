import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_trend_discovery_checkpoint import freeze_sample
from scripts.validate_trend_publication_pair import build_handoff, validate
from scripts import trend_health
from scripts.trend_priority import rank_selected
from test_trend_industry_report import observed_health, published, pending_health, priority_audit


class PublicationPairTests(unittest.TestCase):
    def test_close_receipt_identifies_only_validated_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry, _ = published()
            audit = root / "data/research/sector_discovery_audit.json"
            audit.parent.mkdir(parents=True)
            audit.write_text(json.dumps(priority_audit()))

            def sha(path):
                return subprocess.check_output(["git", "hash-object", str(path)], text=True).strip()

            registry["scan_audit"].update(freeze_sample(registry["trade_date"], sha(audit)))
            health = trend_health.build(registry, priority_audit(), require_sessions=True)
            rank_selected(registry, health, priority_audit())
            documents = dict(registry=registry, handoff=build_handoff(registry, health), health=health)
            cmd = [sys.executable, "scripts/validate_trend_publication_pair.py", "--close-input-root", tmp]
            for name, value in documents.items():
                path = root / name
                path.write_bytes((json.dumps(value, ensure_ascii=False) + "\r\n").encode())
                cmd.extend(["--" + name, str(path)])
            receipt = json.loads(subprocess.check_output(cmd))
            self.assertEqual(receipt["trade_date"], registry["trade_date"])
            for name in documents:
                self.assertEqual(receipt["proposed_" + name + "_blob_sha"], sha(root / name))
            # Equal labels cannot vouch for a changed source snapshot.
            snapshot = copy.deepcopy(health)
            snapshot["sector_history"][-1]["industries"]["S340501"]["r"] += 1
            (root / "health").write_text(json.dumps(snapshot))
            failed = subprocess.run(cmd, capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn(b"HEALTH_MARKET_SNAPSHOT_MISMATCH", failed.stdout)
            self.assertNotIn(b"proposed_", failed.stdout)
            (root / "health").write_text(json.dumps(health))
            original = (root / "registry").read_bytes()
            bad = copy.deepcopy(registry)
            bad["scan_audit"]["notes"] = ("https://github.com/xwan008/a-market-data/blob/"
                                          + sha(audit) + "/data/research/sector_discovery_audit.json")
            (root / "registry").write_text(json.dumps(bad))
            self.assertIn(b"EVIDENCE_URL_USES_FILE_BLOB_AS_COMMIT", subprocess.run(cmd, capture_output=True).stdout)
            (root / "registry").write_bytes(original)
            for path in (audit, root / "health"):
                original = path.read_bytes()
                path.write_bytes(original + (b" " if path == audit else b"\xdf"))
                failed = subprocess.run(cmd, stdout=subprocess.PIPE)
                self.assertNotEqual(failed.returncode, 0)
                result = json.loads(failed.stdout)
                self.assertEqual(result["status"], "BLOCKED")
                self.assertFalse(any(key.startswith("proposed_") for key in result))
                path.write_bytes(original)

            unscored = {k: v for k, v in registry.items() if k != "priority_scores"}
            (root / "registry").write_text(json.dumps(unscored))
            failed = subprocess.run(cmd, stdout=subprocess.PIPE)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("priority_source_mismatch", failed.stdout.decode())

            # Internally coherent numbers still need to match the bound audit.
            score = next(iter(registry["priority_scores"].values()))
            score["factors"]["breadth"] += 5
            score["base"] += 1
            score["total"] += 1
            self.assertEqual(validate(registry, documents["handoff"], health), [])
            (root / "registry").write_text(json.dumps(registry))
            failed = subprocess.run(cmd, stdout=subprocess.PIPE)
            self.assertIn("priority_source_mismatch", failed.stdout.decode())
            self.assertNotEqual(failed.returncode, 0)

    def test_valid_pair(self):
        self.assertEqual(validate(*published()), [])

    def test_generated_handoff_matches_published_pair(self):
        r, h = published()
        original = copy.deepcopy(r)
        health = pending_health(r)
        proposed = build_handoff(r, health)
        self.assertEqual(validate(r, proposed, health), [])
        for signal in proposed["signals"]:
            self.assertEqual(signal.pop("theme_health")["protection_status"], "待评估")
        self.assertEqual(proposed, {**h, "source": {"task": h["source"]["task"]}})
        self.assertEqual(r, original)

    def test_generated_handoff_matches_priority_ranks_and_parent_observation(self):
        r, _ = published()
        r["trends"][0]["market_state"] = "观察"
        r["trends"][0], r["trends"][1] = r["trends"][1], r["trends"][0]
        for rank, theme in enumerate(r["trends"][:2], 1):
            theme["priority_rank"] = rank
        h = build_handoff(r, pending_health(r))
        self.assertEqual([s["trend_name"] for s in h["signals"]],
                         [t["trend_name"] for t in r["trends"][:2]])
        self.assertEqual(h["signals"][1]["theme_market_state"], "观察")
        self.assertEqual(validate(r, h), [])

    def test_generated_handoff_empty_and_invalid_selection(self):
        r, _ = published()
        for theme in r["trends"]:
            theme["in_new_position_priority"] = False
            theme["priority_exclusion_reason"] = "本轮模型选择不交接，保留已确认行业继续研究"
        h = build_handoff(r, pending_health(r))
        self.assertEqual(h["signals"], [])
        self.assertEqual(validate(r, h, require_health=True), [])
        pending = r["trends"][2]
        pending["in_new_position_priority"] = True
        pending["priority_rank"] = 1
        h = build_handoff(r, pending_health(r))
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


class HealthPublicationTests(unittest.TestCase):
    def setUp(self):
        self.registry, _ = published()
        self.health = pending_health(self.registry)
        self.handoff = build_handoff(self.registry, self.health)

    def test_all_projected_combinations_at_the_buy_gate(self):
        from scripts.validate_theme_handoff_routes import check_theme_routes
        allowed = {
            "正常/未触发": {"持有", "警戒", "防御", "退出"},
            "放缓": {"警戒", "防御", "退出"},
            "衰减": {"防御", "退出"},
            "高风险": {"防御", "退出"},
        }
        handoff = build_handoff(self.registry, observed_health(self.registry))
        observation = handoff["signals"][0]["theme_health"]
        for label, valid in allowed.items():
            for status in trend_health.PROTECTION_RANK:
                with self.subTest(health=label, protection=status):
                    observation.update(health=label, protection_status=status)
                    errors = validate(self.registry, handoff, require_health=True)
                    if status in valid:
                        self.assertEqual(errors, [])
                    else:
                        self.assertIn("HEALTH_PROTECTION_CONFLICT", str(errors))
                        with self.assertRaisesRegex(ValueError, "HEALTH_PROTECTION_CONFLICT"):
                            check_theme_routes(handoff, {}, self.registry)

    def test_matching_files_cannot_override_protection_or_market_evidence(self):
        from scripts.render_trend_report import render_report
        metrics = dict(previous_m3=4, r=-.3, b1=.2, m3=1)
        original = observed_health(self.registry, **metrics)
        handoff = build_handoff(self.registry, original)
        row = original["latest"][0]
        self.assertEqual((row["health"], row["protection_status"]), ("高风险", "防御"))
        self.assertEqual(validate(self.registry, handoff, original), [])
        # The health file's latest row and final daily row share the same object.
        bad = copy.deepcopy(original)
        bad["latest"][0]["protection_status"] = "持有"
        handoff["signals"][0]["theme_health"]["protection_status"] = "持有"
        self.assertEqual(bad["daily_observations"][-1]["trends"], bad["latest"])
        self.assertIn("HEALTH_PROTECTION_CONFLICT", str(validate(self.registry, handoff, bad)))
        with self.assertRaisesRegex(ValueError, "HEALTH_PROTECTION_CONFLICT"):
            build_handoff(self.registry, bad)
        with self.assertRaisesRegex(ValueError, "HEALTH_PROTECTION_CONFLICT"):
            render_report(self.registry, handoff, bad, True)

        # A legitimate high-risk exit from a different market cannot be substituted.
        other = observed_health(self.registry, **dict(metrics, m3=-1, m5=-1, b3=.2))
        exit_route = build_handoff(self.registry, other)
        self.assertEqual(other["latest"][0]["protection_status"], "退出")
        self.assertEqual(validate(self.registry, exit_route, other), [])
        other["sector_history"] = original["sector_history"]
        self.assertIn("HEALTH_OBSERVATION_MISMATCH", str(validate(self.registry, exit_route, other)))
        self.assertNotIn("退出预警", render_report(self.registry, exit_route, other, True))

    def test_replay_checks_unselected_themes_changes_and_raw_history(self):
        for theme in self.registry["trends"]:
            theme.update(in_new_position_priority=False, priority_exclusion_reason="本轮未选入新仓，保留跟踪研究")
            theme.pop("priority_rank", None)
        health = observed_health(self.registry, r=-.3, b1=.2)
        handoff = build_handoff(self.registry, health)
        self.assertEqual(handoff["signals"], [])
        self.assertEqual(validate(self.registry, handoff, health), [])
        for field, value in (("protection_status", "持有"), ("protection_rank", 0),
                             ("protection_color", "GREEN"), ("protection_reason", "缺少依据"),
                             ("health_rank", False), ("health", "放缓"),
                             ("protection_change_vs_previous_observation", "IMPROVED")):
            with self.subTest(field=field):
                bad = copy.deepcopy(health)
                bad["latest"][0][field] = value
                self.assertIn("HEALTH_OBSERVATION_MISMATCH", str(validate(self.registry, handoff, bad)))
        for history in ([], health["sector_history"][:-1], health["sector_history"][::-1]):
            self.assertTrue(validate(self.registry, handoff, dict(health, sector_history=history)))

    def test_market_replay_uses_raw_values_without_fetching_history(self):
        from unittest.mock import patch
        # Both figures round to -0.0000 / 0.0000 but the protection threshold is strictly negative.
        for strength, status in ((-.00001, "警戒"), (0, "持有")):
            health = observed_health(self.registry, r=strength, b1=.25)
            handoff = build_handoff(self.registry, health)
            self.assertEqual(health["latest"][0]["protection_status"], status)
            self.assertEqual(validate(self.registry, handoff, health), [])
        day = priority_audit()
        ranked = trend_health.build(self.registry, day, require_sessions=True)
        projected = build_handoff(self.registry, ranked)
        with patch.object(trend_health, "recover_history", side_effect=AssertionError("must not fetch")):
            self.assertEqual(validate(self.registry, projected, ranked, sector=day), [])

    def test_buy_requires_explicit_health_even_when_all_observations_are_pending(self):
        self.assertFalse(validate(self.registry, self.handoff, require_health=True))
        for signal in self.handoff["signals"]:
            del signal["theme_health"]
        self.assertFalse(validate(self.registry, self.handoff))
        self.assertIn("incomplete_health_handoff", validate(self.registry, self.handoff, require_health=True))
        self.assertTrue(validate(self.registry, self.handoff, self.health))

    def test_mismatch_rejected_but_pending_is_valid(self):
        self.assertFalse(validate(self.registry, self.handoff, self.health))
        for key, value in (("episode_id", "other"), ("protection_status", "持有"),
                           ("protection_change_vs_previous_observation", "IMPROVED"),
                           ("confirmed_core_industry_codes", ["S999999"]), ("health", "衰减")):
            with self.subTest(field=key):
                bad = copy.deepcopy(self.handoff)
                bad["signals"][0]["theme_health"][key] = value
                self.assertTrue(validate(self.registry, bad, self.health))
        bad = copy.deepcopy(self.handoff)
        del bad["signals"][0]["theme_health"]
        self.assertTrue(validate(self.registry, bad, self.health))
        bad = copy.deepcopy(self.health)
        bad["trade_date"] = "2000-01-01"
        self.assertTrue(validate(self.registry, self.handoff, bad))
        with self.assertRaises(ValueError):
            build_handoff(self.registry, bad)

    def test_partial_coverage_preserves_route_and_buy_comparison(self):
        from scripts import research_model_top1 as model
        from trend_buy_priority_fixture import add_priority
        for item in self.health["latest"]:
            if item["status"] == "INSUFFICIENT_HISTORY":
                item.update(status="INCOMPLETE_CORE_COVERAGE", health="未评估",
                            reason="核心行业在四日窗口内缺少有效数据。")
        handoff = build_handoff(self.registry, self.health)
        self.assertFalse(validate(self.registry, handoff, self.health))
        by_industry = model.industry_health(handoff)
        self.assertTrue(any(r["status"] == "INCOMPLETE_CORE_COVERAGE" for r in by_industry.values()))
        self.assertTrue(all(r["protection_status"] == "待评估" for r in by_industry.values()))
        picks = [{"top1_code": str(600001+n), "industry_code": code, "status": "COMPLETE", "candidate_codes": []}
                 for n, code in enumerate(list(by_industry)[:2])]
        day = handoff["trade_date"]
        evidence = {"as_of_date": day, "top1_selection": {
            "trade_date": day, "source_blob": "test", "items": picks}}
        add_priority(evidence)
        for row in evidence["priority_assessment"]["items"]:
            row["protection_status"] = "待评估"
        bad = copy.deepcopy(evidence)
        bad["priority_assessment"]["items"][0]["protection_status"] = "持有"
        with self.assertRaisesRegex(ValueError, "PRIORITY_HEALTH_MISMATCH"):
            model.normalize_evidence(b"", bad, handoff=handoff)
        actual = model.normalize_evidence(b"", evidence, handoff=handoff)
        result = model.project_priority(actual, [{"code": p["top1_code"]} for p in picks])
        self.assertEqual(result["status"], "RANKED")
        self.assertEqual([x["rank"] for x in result["items"]], [1, 2])
        self.assertTrue(all(x["theme_health"]["protection_status"] == "待评估"
                            and not x["watch_only"] for x in result["items"]))

    def test_uncovered_industry_cannot_inherit_assessed_state(self):
        from scripts.research_model_top1 import industry_health
        data = {"signals": [{"industry_codes": ["A", "B"], "theme_health": {
            "confirmed_core_industry_codes": ["A"], "status": "ASSESSED", "health": "衰减",
            "protection_status": "防御", "protection_change_vs_previous_observation": "WORSENED"}}]}
        rows = industry_health(data)
        self.assertEqual(rows["A"]["protection_status"], "防御")
        self.assertEqual(rows["B"]["protection_status"], "待评估")
        self.assertEqual(rows["B"]["protection_change_vs_previous_observation"], "NOT_COMPARABLE")

    def test_live_route_rejects_absent_health_before_company_data(self):
        from scripts.validate_theme_handoff_routes import check_theme_routes
        for signal in self.handoff["signals"]:
            del signal["theme_health"]
        with self.assertRaisesRegex(ValueError, "incomplete_health_handoff"):
            check_theme_routes(self.handoff, {}, self.registry)

    def test_overlapping_themes_keep_sources_and_one_protection_observation(self):
        from itertools import permutations
        from scripts.validate_theme_handoff_routes import routes_by_industry
        from scripts.research_model_top1 import industry_health
        def signal(name, protection, change, core=True):
            return {"trend_name": name, "industry_codes": ["S123456"], "theme_health": {
                "confirmed_core_industry_codes": ["S123456"] if core else ["S234567"],
                "episode_id": name + "#2026-12-08", "reason": name + " evidence",
                "status": "ASSESSED" if protection != "待评估" else "INCOMPLETE_CORE_COVERAGE",
                "protection_status": protection, "protection_change_vs_previous_observation": change}}
        shared = [signal("C", "待评估", "NOT_COMPARABLE"), signal("A", "持有", "IMPROVED"),
                  signal("B", "防御", "WORSENED"), signal("D", "退出", "WORSENED", False)]
        expected = industry_health({"signals": shared})
        for order in permutations(shared):
            self.assertEqual(industry_health({"signals": order}), expected)
            self.assertEqual(routes_by_industry(order)["S123456"][0]["trend_name"], "A")
        item = expected["S123456"]
        self.assertEqual([s["trend_name"] for s in item["sources"]], ["A","B","C","D"])
        self.assertEqual(item["sources"][-1]["status"], "OUTSIDE_CONFIRMED_CORE")
        self.assertEqual((item["primary_trend_name"], item["trend_name"], item["protection_status"],
                          item["protection_change_vs_previous_observation"], item["reason"]),
                         ("A", "B", "防御", "WORSENED", "B evidence"))
        shared[2]["theme_health"]["protection_status"] = "持有"
        self.assertEqual(industry_health({"signals": shared[::-1]})["S123456"]["trend_name"], "A")
        self.assertEqual(industry_health({"signals": shared[::3]})["S123456"]["protection_status"], "待评估")

    def test_invalid_or_misaligned_history_cannot_be_reset(self):
        from scripts import trend_health
        from pathlib import Path
        import json, tempfile
        with tempfile.TemporaryDirectory() as d:
            prior = Path(d) / "prior.json"
            baseline = trend_health.observation_file({"trade_date": "2026-12-07"}, {}, [], [])
            for bad in ({}, dict(baseline, daily_observations=[]), dict(baseline, latest=[{}]),
                        dict(baseline, sector_history=None), dict(baseline, trade_date="2026-12-08")):
                prior.write_text(json.dumps(bad))
                with self.assertRaisesRegex(ValueError, "INVALID_PREVIOUS_HEALTH"):
                    trend_health.prepare(self.registry, Path(d)/"missing", prior, previous_day="2026-12-07")
            prior.write_text("{")
            with self.assertRaisesRegex(ValueError, "PREVIOUS_HEALTH_UNAVAILABLE"):
                trend_health.prepare(self.registry, Path(d)/"missing", prior)

    def test_missing_auxiliary_market_data_preserves_frozen_history(self):
        from scripts import trend_health
        from pathlib import Path
        import json, tempfile
        with tempfile.TemporaryDirectory() as d:
            previous = Path(d) / "seed.json"
            history = [{"trade_date": "2026-12-07", "industries": {}}]
            baseline = trend_health.observation_file({"trade_date": "2026-12-07"}, {}, history, [])
            previous.write_text(json.dumps(baseline))
            output = trend_health.prepare(self.registry, Path(d) / "missing.json", previous)
            self.assertEqual(output["sector_history"], history)
            proposed = build_handoff(self.registry, output)
            self.assertFalse(validate(self.registry, proposed, output))
            self.assertTrue(all(s["theme_health"]["protection_status"] == "待评估"
                                for s in proposed["signals"]))


if __name__ == "__main__":
    unittest.main()
