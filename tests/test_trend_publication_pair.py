import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from scripts.validate_trend_publication_pair import build_handoff, validate
from scripts.trend_priority import rank_selected
from test_trend_industry_report import published, pending_health, priority_audit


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

            registry["scan_audit"]["source_latest_blob_sha"] = sha(audit)
            health = pending_health(registry)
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
            self.assertNotIn("theme_health", signal)
            self.assertNotIn("theme_market_state", signal)
            self.assertEqual(set(signal["industry_health"]), set(signal["industry_codes"]))
        self.assertEqual(proposed, h)
        self.assertEqual(r, original)

    def test_generated_handoff_matches_priority_ranks(self):
        r, _ = published()
        r["trends"][0], r["trends"][1] = r["trends"][1], r["trends"][0]
        for rank, theme in enumerate(r["trends"][:2], 1):
            theme["priority_rank"] = rank
        h = build_handoff(r, pending_health(r))
        self.assertEqual([s["trend_name"] for s in h["signals"]],
                         [t["trend_name"] for t in r["trends"][:2]])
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

    def test_legacy_parent_state_is_forbidden(self):
        r, h = published()
        r["trends"][0]["market_state"] = "观察"
        self.assertIn("invalid_industry_group", validate(r, h))
        r, h = published()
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

    def test_buy_requires_explicit_health_even_when_all_observations_are_pending(self):
        for s in self.handoff["signals"]:
            del s["industry_health"]
        self.assertIn("incomplete_health_handoff", validate(self.registry, self.handoff))

    def test_mismatch_rejected_but_pending_is_valid(self):
        self.assertEqual(validate(self.registry, self.handoff, self.health), [])
        for k, value in (("episode_id", "wrong"), ("protection_status", "持有"),
                         ("industry_code", "S000000"), ("health", "放缓"), ("reason", "")):
            h = copy.deepcopy(self.handoff)
            next(iter(h["signals"][0]["industry_health"].values()))[k] = value
            self.assertTrue(validate(self.registry, h, self.health))
            self.assertTrue(validate(self.registry, h))
        self.health["scope"] = "THEME"
        self.assertTrue(validate(self.registry, self.handoff, self.health))

    def test_shared_industry_has_one_path_and_one_observation(self):
        from scripts.research_model_top1 import industry_health
        t = copy.deepcopy(self.registry["trends"][0])
        t.update(trend_name="另一产业逻辑", episode_id="另一产业逻辑#2026-12-08")
        t["industry_assessments"][0]["benefit_level"] = "DIRECT"
        self.registry["trends"].append(t)
        health = pending_health(self.registry)
        self.assertEqual(self.health, health)
        h = build_handoff(self.registry, health)
        self.assertEqual(validate(self.registry, h, health), [])
        self.assertEqual(len(industry_health(h)), 2)
        code = t["industry_codes"][0]
        h["signals"][-1]["industry_health"][code]["reason"] = "不同保护判断"
        self.assertTrue(validate(self.registry, h))
        with self.assertRaises(ValueError):
            industry_health(h)
        t["industry_assessments"][0]["market_state"] = "观察"
        self.assertIn("cross_theme_industry_lifecycle_mismatch", validate(self.registry, h))

    def test_priority_reads_exact_industry_and_honors_exit(self):
        from scripts.research_model_top1 import bind_priority_health
        a, b = self.registry["trends"][:2]
        for k in ("industry_assessments", "industry_codes", "industry_names"):
            a[k].extend(b[k])
        self.registry["trends"].remove(b)
        self.health["latest"][1].update(status="ASSESSED", health="高风险", health_rank=3,
            protection_status="退出", protection_rank=3, protection_reason="行业多日结构失效")
        h = build_handoff(self.registry, self.health)
        self.assertEqual(validate(self.registry, h, self.health), [])
        bad = copy.deepcopy(self.health)
        bad["latest"][1]["protection_rank"] = 0
        self.assertIn("health_publication_invalid", validate(self.registry, h, bad))
        with self.assertRaisesRegex(ValueError, "HEALTH_LABEL_RANK_MISMATCH"):
            build_handoff(self.registry, bad)
        ev = dict(as_of_date=h["trade_date"], top1_selection={"items": [
            dict(top1_code=str(i), industry_code=c) for i, c in enumerate(a["industry_codes"])]},
            priority_assessment={"items": [dict(code="0", protection_status="待评估"),
                                            dict(code="1", protection_status="退出")]})
        with self.assertRaisesRegex(ValueError, "PRIORITY_EXIT_OBSERVE_ONLY"):
            bind_priority_health(copy.deepcopy(ev), h)
        items = ev["priority_assessment"]["items"]
        items[1]["watch_only"] = True
        bind_priority_health(ev, h)
        self.assertEqual([x["industry_health"]["protection_status"] for x in items], ["待评估", "退出"])

    def test_invalid_or_misaligned_history_cannot_be_reset(self):
        from scripts import trend_health
        from pathlib import Path
        import json, tempfile
        with tempfile.TemporaryDirectory() as d:
            prior = Path(d) / "prior.json"
            baseline = trend_health.observation_file({"trade_date": "2026-12-07", "trends": []}, {}, [], [])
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
            baseline = trend_health.observation_file({"trade_date": "2026-12-07", "trends": []}, {}, history, [])
            previous.write_text(json.dumps(baseline))
            output = trend_health.prepare(self.registry, Path(d) / "missing.json", previous)
            self.assertEqual(output["sector_history"], history)
            proposed = build_handoff(self.registry, output)
            self.assertFalse(validate(self.registry, proposed, output))
            self.assertTrue(all(i["protection_status"] == "待评估"
                                for s in proposed["signals"] for i in s["industry_health"].values()))


if __name__ == "__main__":
    unittest.main()
