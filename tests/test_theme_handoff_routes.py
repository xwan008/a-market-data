import copy
import hashlib
import json
import tempfile
from unittest.mock import patch
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from validate_theme_handoff_routes import check_theme_routes
import intraday_focus_collector as focus


def independent_route(registry, handoff):
    from scripts.industry_lifecycle import industry_route_lifecycle
    from scripts.trend_health import health_one, observation_file, handoff_observation
    day = registry["trade_date"]
    registry["schema_version"] = 3
    handoff["schema_version"] = 2
    registry["scan_audit"].update(sw3_lifecycle_contract="SW3_V1", active_research_contract="ACTIVE_ONLY_V1")
    for t in registry["trends"]:
        t.pop("market_state", None)
        t.setdefault("episode_id", t["trend_name"] + "#" + day)
        t.setdefault("industry_assessments", [])
        if t["industry_assessments"] and "industry_codes" not in t:
            t["industry_codes"] = [a["industry_code"] for a in t["industry_assessments"]]
            t["industry_names"] = [a["industry_name"] for a in t["industry_assessments"]]
        if not t["industry_assessments"]:
            t["industry_assessments"] = [{"industry_code": c, "industry_name": n,
                "market_state": "趋势确认", "benefit_level": "CORE"}
                for c, n in zip(t["industry_codes"], t["industry_names"])]
        for row in t["industry_assessments"]:
            row["industry_lifecycle"] = {"episodes": [{
                "episode_id": row["industry_code"] + "#" + day,
                "d123_stage": "D1", "d123_decision": "CONFIRMED" if row["market_state"] == "趋势确认" else "PENDING",
                "d123_decision_trade_date": day if row["market_state"] == "趋势确认" else None}]}
    for signal in handoff["signals"]:
        t = next(t for t in registry["trends"] if t["trend_name"] == signal["trend_name"])
        rows = {r["industry_code"]: r for r in t["industry_assessments"]
                if r["market_state"] == "趋势确认"}.values()
        health = observation_file(registry, {}, [], [health_one(r, []) for r in rows])
        signal.update(industry_health={r["industry_code"]: handoff_observation(r, health)
                                       for r in rows if r["industry_code"] in signal["industry_codes"]},
                      market_state="趋势确认",
                      industry_display_names=[t["trend_name"] + " - " + n for n in signal["industry_names"]],
                      industry_lifecycles=[industry_route_lifecycle(a) for a in t["industry_assessments"] if a["industry_code"] in signal["industry_codes"]])
    return handoff, registry


def fixtures():
    handoff = {
        "schema_version": 1, "result_kind": "a_share_trend_handoff",
        "trade_date": "2026-10-09", "signals": [
            {"rank": 1, "trend_name": "农业/粮食安全", "trend_state": "T1",
             "market_state": "候选趋势", "mapping_status": "resolved",
             "industry_codes": ["S110101", "S110502"],
             "industry_names": ["种子", "粮油加工"]}]}
    index = {
        "trade_date": "2026-10-09", "validation": {"status": "passed"},
        "industries": {
            "S110101": {"industry_name": "种子", "company_count": 6,
                        "manifest_file": "path/a", "part_count": 2},
            "S110502": {"industry_name": "粮油加工", "company_count": 8,
                        "manifest_file": "path/b", "part_count": 2},
            "S110102": {"industry_name": "粮食种植", "company_count": 2,
                        "manifest_file": "path/c", "part_count": 1},
        }}
    registry = {
        "result_kind": "a_share_trend_registry", "status": "COMPLETE",
        "trade_date": "2026-10-09", "trends": [
            {"trend_name": "农业/粮食安全", "trend_state": "T1",
             "market_state": "候选趋势", "in_new_position_priority": True,
             "priority_rank": 1,
             "industry_codes": ["S110101", "S110502"],
             "industry_names": ["种子", "粮油加工"]}]}
    registry["scan_audit"] = {"full_market_scan_completed": True, "state_migration_gate": {"mode": "full_close", "current_trade_date": registry["trade_date"]}}
    independent_route(registry, handoff)
    return handoff, index, registry


class UpstreamRouteCheckTests(unittest.TestCase):
    def test_existing_contract_accepts_multiple_verified_industry_codes(self):
        handoff, index, registry = fixtures()
        result = check_theme_routes(handoff, index, registry)
        self.assertEqual(result["theme_count"], 1)
        self.assertEqual(result["unique_industry_count"], 2)
        self.assertEqual(result["status"], "ROUTING_IDENTITY_VALIDATED")
        self.assertTrue(result["identity_only"])

    def test_archived_pair_remains_readable_but_cannot_start_new_research(self):
        from prepare_trend_buy_candidates import prepare
        from scripts.research_model_top1 import industry_health
        from scripts.validate_trend_publication_pair import build_handoff, validate
        archive = Path(__file__).resolve().parents[1] / "validation/archive/2026-12-28"
        r, h = [json.loads((archive / name).read_bytes())
                for name in ("trend_registry.json", "trend_handoff.json")]
        self.assertEqual(validate(r, h), [])
        with self.assertRaisesRegex(ValueError, "SW3_HANDOFF_REQUIRED"):
            build_handoff(r, dict(trade_date=r["trade_date"], scope="SW3"))
        with self.assertRaisesRegex(ValueError, "SW3_HANDOFF_REQUIRED"):
            industry_health(h)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "research").mkdir()
            (root / "data/low_risk").mkdir(parents=True)
            (root / "research/trend_registry.json").write_text(json.dumps(r))
            (root / "research/trend_handoff.json").write_text(json.dumps(h))
            (root / "data/low_risk/index.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "SW3_HANDOFF_REQUIRED"):
                prepare(root)

    def test_prescreen_rejects_missing_observation_but_accepts_pending(self):
        from prepare_trend_buy_candidates import validate_live_input
        h, index, registry = fixtures()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "research").mkdir()
            (root / "data/low_risk").mkdir(parents=True)
            (root / "research/trend_registry.json").write_text(json.dumps(registry))
            (root / "data/low_risk/index.json").write_text(json.dumps(index))
            path = root / "research/trend_handoff.json"
            path.write_text(json.dumps(h))
            self.assertEqual(validate_live_input(root)["unique_industry_count"], 2)
            del h["signals"][0]["industry_health"]
            path.write_text(json.dumps(h))
            with self.assertRaisesRegex(ValueError, "incomplete_health_handoff"):
                validate_live_input(root)

    def test_cross_industry_expansion_not_limited_to_initial_seed(self):
        handoff, index, registry = fixtures()
        # S110102 had only 2 stocks; still routeable if upstream research
        # INDEPENDENTLY verifies business and market evidence.
        handoff["signals"][0]["industry_codes"].append("S110102")
        handoff["signals"][0]["industry_names"].append("粮食种植")
        registry["trends"][0]["industry_codes"].append("S110102")
        registry["trends"][0]["industry_names"].append("粮食种植")
        registry["trends"][0]["industry_assessments"] = []
        independent_route(registry, handoff)
        self.assertEqual(check_theme_routes(handoff, index, registry)["unique_industry_count"], 3)

    def test_unknown_code_is_never_published(self):
        handoff, index, registry = fixtures()
        handoff["signals"][0]["industry_codes"][1] = "S999999"
        registry["trends"][0]["industry_codes"][1] = "S999999"
        registry["trends"][0]["industry_assessments"] = []
        independent_route(registry, handoff)
        with self.assertRaisesRegex(ValueError, "no_universe_industry_code"):
            check_theme_routes(handoff, index, registry)

    def test_wrong_code_name_pair_is_blocked(self):
        handoff, index, registry = fixtures()
        handoff["signals"][0]["industry_names"][1] = "种子"
        registry["trends"][0]["industry_names"][1] = "种子"
        registry["trends"][0]["industry_assessments"] = []
        independent_route(registry, handoff)
        with self.assertRaisesRegex(ValueError, "industry_name_code_mismatch"):
            check_theme_routes(handoff, index, registry)

    def test_same_day_required_and_duplicates_rejected(self):
        handoff, index, registry = fixtures()
        index["trade_date"] = "2026-10-08"
        with self.assertRaisesRegex(ValueError, "trade_date_mismatch"):
            check_theme_routes(handoff, index, registry)
        index["trade_date"] = "2026-10-09"
        handoff["signals"][0]["industry_codes"].append("S110101")
        handoff["signals"][0]["industry_names"].append("种子")
        registry["trends"][0]["industry_codes"].append("S110101")
        registry["trends"][0]["industry_names"].append("种子")
        registry["trends"][0]["industry_assessments"] = []
        independent_route(registry, handoff)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            check_theme_routes(handoff, index, registry)

    def test_registry_and_handoff_must_match(self):
        handoff, index, registry = fixtures()
        registry["trends"][0]["industry_codes"] = ["S110101"]
        registry["trends"][0]["industry_assessments"] = registry["trends"][0]["industry_assessments"][:1]
        with self.assertRaisesRegex(ValueError, "publication_pair_invalid"):
            check_theme_routes(handoff, index, registry)

    def test_new_route_can_contain_only_verified_confirmed_subset(self):
        h, idx, r = fixtures()
        day = "2026-10-27"
        r["schema_version"] = 2
        r["trends"][0]["episode_id"] = "合成方向#2026-10-27"
        h["trade_date"] = idx["trade_date"] = r["trade_date"] = day
        r["scan_audit"] = {
            "full_market_scan_completed": True,
            "state_migration_gate": {"mode": "full_close", "current_trade_date": day}
        }
        h["signals"][0]["market_state"] = "趋势确认"
        r["trends"][0]["market_state"] = "趋势确认"
        r["trends"][0]["industry_assessments"] = [
            {"industry_code": "S110101", "industry_name": "种子",
             "market_state": "趋势确认", "benefit_level": "CORE"},
            {"industry_code": "S110502", "industry_name": "粮油加工",
             "market_state": "观察", "benefit_level": "RELATED"}
        ]
        h["signals"][0]["industry_codes"] = ["S110101"]
        h["signals"][0]["industry_names"] = ["种子"]
        independent_route(r, h)
        self.assertEqual(check_theme_routes(h, idx, r)["unique_industry_count"], 1)
        h["signals"][0]["industry_codes"].append("S110502")
        h["signals"][0]["industry_names"].append("粮油加工")
        with self.assertRaisesRegex(ValueError, "publication_pair_invalid"):
            check_theme_routes(h, idx, r)

    def test_zero_verified_routes_do_not_require_company_index(self):
        h, idx, r = fixtures()
        day = "2026-10-27"
        r["schema_version"] = 2
        r["trends"][0]["episode_id"] = "合成方向#2026-10-27"
        h["trade_date"] = r["trade_date"] = day
        r["scan_audit"] = {
            "full_market_scan_completed": True,
            "state_migration_gate": {"mode": "full_close", "current_trade_date": day}
        }
        r["trends"][0]["in_new_position_priority"] = False
        h["signals"] = []
        independent_route(r, h)
        r["trends"][0]["priority_exclusion_reason"] = "本轮无新仓方向，保留独立确认行业观察"
        self.assertEqual(
            check_theme_routes(h, {}, r)["status"], "NO_ELIGIBLE_CONFIRMED_TREND")
        with self.assertRaisesRegex(ValueError, "registry_required_for_verified_handoff"):
            check_theme_routes(h, {}, None)

    def test_formal_workflow_enforces_pair_and_nothing_to_publish(self):
        root = Path(__file__).resolve().parents[1]
        formal = (root / ".github/workflows/run-trend-buy-formal.yml").read_text()
        direct = (root / "scripts/build_trend_buy_manual_research.py").read_text()
        snapshot = (root / ".github/workflows/update-intraday-snapshot.yml").read_text()
        self.assertIn("check_theme_routes(handoff,index,registry)", formal)
        self.assertIn("NO_ELIGIBLE_CONFIRMED_TREND", formal)
        # The original four production steps stay gated. The optional report
        # view is separately gated and may only run after successful readback.
        production, report = formal.split("      - name: Generate optional verified report view after formal readback", 1)
        self.assertEqual(production.count("if: steps.admission.outputs.should_run == 'true'"), 4)
        self.assertIn("FINAL_MAIN_HANDOFF_READBACK_OK", production)
        self.assertIn("if: steps.admission.outputs.should_run == 'true'", report)
        self.assertIn("continue-on-error: true", report)
        self.assertIn("--report-readback", report)
        self.assertIn("if: steps.report_view.outcome == 'success'", report)
        self.assertNotIn("git push", report)
        self.assertNotIn("git add", report)
        # The validated pair has one publication entry point. Git race and
        # exact two-file commit behavior are exercised in test_trend_buy_publication.
        self.assertIn("run_model_top1_formal.py", production)
        self.assertIn("from scripts.trend_buy_publication import publish_pair", production)
        self.assertEqual(formal.count("publish_pair("), 1)
        publish = production.index("publish_pair(")
        self.assertLess(production.index("TOP1_HANDOFF_SCOPE_VERIFIED"), publish)
        self.assertLess(production.index("validate_published_priority(f,e)"), publish)
        self.assertLess(publish, production.index("FINAL_MAIN_HANDOFF_READBACK_OK"))
        self.assertIn("for p in research/trend_buy_formal_result.json research/trend_buy_handoff.json", production)
        self.assertNotIn("git push", formal)
        self.assertIn("validate_live_input(ROOT)", direct)
        self.assertLess(direct.index("validate_live_input(ROOT)"), direct.index("out=build("))
        self.assertIn("validate_recovery_source(previous,day,manual)", formal)
        self.assertIn("NO_ELIGIBLE_CONFIRMED_TREND", direct)
        # The sole collector enforces the slot gate and emits the formal research envelope itself.
        # Keep deployment boundary and readback checks; runtime behavior is tested below.
        self.assertNotIn("FOCUS_MODE:", snapshot)
        self.assertNotIn("EXPECTED_BASELINE_DATE:", snapshot)
        self.assertIn("focus_formal:", snapshot)
        self.assertNotIn("focus_shadow:", snapshot)
        self.assertIn("python3 scripts/intraday_focus_collector.py", snapshot)
        self.assertNotIn("unittest discover", snapshot)
        ci = (root / ".github/workflows/validate-intraday-continuity.yml").read_text()
        self.assertIn("test_intraday_focus_collector.py", ci)
        self.assertIn(".github/workflows/update-intraday-snapshot.yml", ci)
        self.assertIn("git add research/intraday_focus_snapshot.json", snapshot)
        self.assertIn("git show FETCH_HEAD:research/intraday_focus_snapshot.json | cmp - focus_formal_public.json", snapshot)
        self.assertNotIn("git add research/trend_buy_formal_result.json", snapshot)
        self.assertNotIn("git add research/trend_buy_handoff.json", snapshot)

    def test_intraday_baseline_checks_actual_paired_inputs(self):
        day = "2026-11-27"
        registry = {"schema_version": 2, "result_kind": "a_share_trend_registry",
                    "status": "COMPLETE", "trade_date": day,
                    "scan_audit": {"full_market_scan_completed": True,
                                   "state_migration_gate": {"mode": "full_close",
                                                            "current_trade_date": day}},
                    "trends": [{"trend_name": "测试方向", "episode_id": "测试方向#2026-11-27",
                                "trend_state": "T1", "market_state": "趋势确认",
                                "in_new_position_priority": True,
                                "industry_assessments": [{"industry_code": "S110101",
                                                          "industry_name": "种子",
                                                          "market_state": "趋势确认",
                                                          "benefit_level": "CORE"}]}]}
        sector = {"schema_version": 1, "result_kind": "a_share_trend_handoff",
                  "trade_date": day, "signals": [{"rank": 1, "trend_name": "测试方向",
                                                  "mapping_status": "resolved",
                                                  "trend_state": "T1", "market_state": "趋势确认",
                                                  "industry_codes": ["S110101"],
                                                  "industry_names": ["种子"]}]}
        independent_route(registry, sector)
        from trend_buy_handoff import TOP1_POLICY, project
        stock = {"code": "600105", "company_name": "测试公司", "industry_code": "S110101",
                 "industry_name": "种子", "trend_name": "测试方向", "market_state": "趋势确认",
                 "trend_state": "T1", "current_price": 10.0, "trend_phase": "INITIATING",
                 "transmission": "SUPPORTED", "research_falsifier": "结构失效",
                 "selection_reason": "合成选择", "strongest_counter": "合成反证", "falsifier": "结构失效"}
        formal = {"schema_version": "trend_buy_result_v3", "result_kind": "a_share_trend_buy_result",
                  "status": "COMPLETE", "mode": "FORMAL", "production_eligible": True,
                  "selection_policy": TOP1_POLICY, "trade_date": day, "run_id": "fixture-run",
                  "eligible": [stock],
                  "top1_by_industry": [{"industry_code": "S110101", "trend_name": "测试方向",
                                        "items": [stock]}],
                  "top1_decisions": [{"industry_code": "S110101", "top1_code": "600105",
                                      "selection_status": "COMPLETE", "candidate_status": "ELIGIBLE",
                                      "monitoring_eligible": True, "candidate": stock}]}
        sector_raw = json.dumps(sector, ensure_ascii=False).encode("utf-8")
        formal["fresh_mainline_provenance"] = {"industry_handoff_sha": hashlib.sha1(
            b"blob " + str(len(sector_raw)).encode() + b"\0" + sector_raw).hexdigest()}
        raw = json.dumps(formal, ensure_ascii=False).encode("utf-8")
        sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        handoff = project(formal, sha)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            research = root / "research"
            research.mkdir()
            def write(name, value):
                (research / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            (research / "trend_buy_formal_result.json").write_bytes(raw)
            write("trend_registry.json", registry)
            write("trend_handoff.json", sector)
            write("trend_buy_handoff.json", handoff)
            with patch.object(focus, "ROOT", root):
                self.assertEqual(focus.baseline(day)["symbols"], ["sh600105"])
                # The monitoring identity contract detects a changed source hash or roster.
                tampered = copy.deepcopy(handoff)
                tampered["source_formal_blob_sha"] = "0" * 40
                write("trend_buy_handoff.json", tampered)
                with self.assertRaisesRegex(ValueError, "BASELINE_BUY_PAIR"):
                    focus.baseline(day)
                write("trend_buy_handoff.json", handoff)
                # A valid pair from another session is not a fresh baseline.
                with self.assertRaisesRegex(ValueError, "BASELINE_SECTOR_DATE"):
                    focus.baseline("2026-11-30")
                bad_sector = copy.deepcopy(sector)
                bad_sector["signals"][0]["industry_codes"] = ["S999999"]
                write("trend_handoff.json", bad_sector)
                with self.assertRaisesRegex(ValueError, "BASELINE_SECTOR_PAIR"):
                    focus.baseline(day)
                # Valid empty sector pair cannot resurrect the same-date old buy list.
                empty_registry = copy.deepcopy(registry)
                empty_registry["trends"][0]["in_new_position_priority"] = False
                empty_registry["trends"][0]["priority_exclusion_reason"] = "本轮无新仓方向，保留独立确认行业观察"
                write("trend_registry.json", empty_registry)
                write("trend_handoff.json", {**sector, "signals": []})
                empty = focus.baseline(day)
                self.assertEqual(empty["scope_status"], "NO_ELIGIBLE_TREND")
                self.assertEqual(empty["symbols"], [])
                self.assertEqual(focus.wrapped(lambda: focus.baseline(day))["status"], "ok")

    def test_empty_company_pool_fails(self):
        handoff, index, registry = fixtures()
        index["industries"]["S110502"]["company_count"] = 0
        with self.assertRaisesRegex(ValueError, "no_universe_member"):
            check_theme_routes(handoff, index, registry)


if __name__ == "__main__":
    unittest.main()
