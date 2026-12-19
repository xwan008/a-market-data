import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "validate_trend_discovery_checkpoint.py"
spec = importlib.util.spec_from_file_location("firstpass", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def sample():
    return {"schema_version": 1, "result_kind": "a_share_firstpass_checkpoint",
            "trade_date": "2026-10-14", "phase": "PRE_HISTORY_PRE_PYTHON",
            "data_cutoff": "2026-10-14T15:00:00+08:00",
            "read_previous_registry": False, "read_python_candidates": False,
            "market_coverage": {"scope": "all available industries", "gaps": []},
            "industry_fact_coverage": {"scope": "broad primary research", "gaps": []},
            "inputs": [{"source": "data/latest.json"}],
            "candidates": [{"direction": "样本趋势", "evidence": [
                {"source": "https://example.org/report", "trade_date": "2026-10-14"}]}]}


def freeze_sample(day, source_sha, directions=()):
    """Controlled evidence for publication and migration tests, independent of live data."""
    from scripts.validate_trend_discovery_checkpoint import freeze, MARKET_INPUTS
    doc = sample()
    doc.update(trade_date=day, data_cutoff=day + "T15:00:00+08:00",
               inputs=[{"source": MARKET_INPUTS[1]}],
               candidates=[{"direction": name, "counter_or_gap": "核心样本覆盖仍需验证",
                            "evidence": [{"source": MARKET_INPUTS[1], "finding": "测试行业结构"}]}
                           for name in directions])
    return dict(freeze(doc, day + "T18:30:00+08:00", source_sha, day + "T18:30:00+08:00"),
                candidate_disposition_audit=[])


class FirstpassCheckpointTests(unittest.TestCase):
    def test_structured_freeze(self):
        self.assertEqual(mod.validate(sample()), [])

    def test_prior_registry_is_forbidden_as_input(self):
        item = sample()
        item["inputs"].append({"source": "research/trend_registry.json"})
        self.assertIn("biased_input_in_firstpass", mod.validate(item))

    def test_python_candidates_forbidden_as_input(self):
        item = sample()
        item["read_python_candidates"] = True
        self.assertIn("isolation_claim_not_explicit", mod.validate(item))

    def test_missing_coverage_is_reported(self):
        item = sample()
        del item["industry_fact_coverage"]
        self.assertIn("industry_fact_coverage_not_audited", mod.validate(item))

    def test_zero_candidates_accepted(self):
        item = sample()
        item["candidates"] = []
        self.assertEqual(mod.validate(item), [])

    def test_freeze_cli_uses_the_input_bytes_and_will_not_replace_a_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            started = mod.datetime.now(mod.BEIJING)
            day = started.date().isoformat()
            payload = sample()
            payload.update(trade_date=day, data_cutoff=day+"T00:00:00+08:00", candidates=[],
                           inputs=[{"source": mod.MARKET_INPUTS[0]}])
            market = root / mod.MARKET_INPUTS[0]
            market.parent.mkdir(parents=True)
            market.write_text(json.dumps({"trade_date": day})+"\n{}\n")
            (root / "input.json").write_text(json.dumps(payload))
            output = root / "frozen.json"
            command = [sys.executable, str(SCRIPT), "--checkpoint", "input.json",
                       "--started-at", started.isoformat(), "--freeze-output", str(output)]
            subprocess.check_output(command, cwd=root)
            frozen = output.read_bytes()
            receipt = json.loads(frozen)
            self.assertEqual(receipt["source_latest_blob_sha"], subprocess.check_output(
                ["git", "hash-object", str(market)], text=True).strip())
            self.assertGreaterEqual(mod._time(receipt["independent_discovery_frozen_at"]), started)
            self.assertNotEqual(subprocess.run(command, cwd=root, capture_output=True).returncode, 0)
            self.assertEqual(output.read_bytes(), frozen)

    def test_close_requires_real_sequence_coverage_and_unchanged_input(self):
        day = "2026-10-14"
        scan = freeze_sample(day, "a" * 40, ["样本趋势"])
        registry = {"scan_audit": scan, "trade_date": day, "generated_at": day + "T18:31:00+08:00",
                    "trends": [{"trend_name": "样本趋势"}]}
        self.assertEqual(mod.validate_close(registry), [])
        self.assertIn("input_mismatch", str(mod.validate_close(registry, market_path=mod.MARKET_INPUTS[0])))
        for key in list(scan):
            bad = copy.deepcopy(registry)
            del bad["scan_audit"][key]
            self.assertTrue(mod.validate_close(bad), key)
        for key, value in (("independent_discovery_count", True), ("source_latest_blob_sha", "b" * 40),
                           ("independent_discovery_frozen_at", day + "T18:05:00+08:00")):
            bad = copy.deepcopy(registry)
            bad["scan_audit"][key] = value
            self.assertTrue(mod.validate_close(bad))
        changed = copy.deepcopy(registry)
        changed["scan_audit"]["independent_discovery"]["candidates"][0]["direction"] = "改写"
        self.assertIn("receipt_mismatch", str(mod.validate_close(changed)))
        self.assertIn("unaccounted_discovery", str(mod.validate_close(dict(registry, trends=[]))))
        self.assertIn("time_inconsistent", str(mod.validate_close(dict(registry, generated_at=day+"T18:29:00+08:00"))))

    def test_close_distinguishes_evidence_gaps_and_merged_directions(self):
        day = "2026-10-14"
        scan = freeze_sample(day, "a" * 40, ["方向甲", "方向乙"])
        registry = dict(scan_audit=scan, trade_date=day, generated_at=day+"T18:31:00+08:00", trends=[])
        record = dict(candidate_name="合并方向", origin="MODEL_ONLY", decision="REVIEWED_NOT_ADMITTED", covered_industries=[],
                      discovery_directions=["方向甲", "方向乙"], market_assessment="当日上涨集中在少数企业",
                      industry_assessment="已查公告但没有交付数据", decisive_reason="新增订单缺乏实际交付佐证",
                      missing_evidence="客户验收进度", recheck_trigger="客户披露验收数量", industry_evidence_status="UNVERIFIED",
                      supporting_evidence=[dict(source=mod.MARKET_INPUTS[1], finding="市场参与度不足")])
        scan["candidate_disposition_audit"] = [record]
        self.assertEqual(mod.validate_close(registry), [])
        snapshot = dict(trade_date=day, status="COMPLETE", auxiliary_only=True, point_in_time_eligible=True,
                        sw3_independent_review_hints=[{"industry_code": "S123456"}],
                        crosscheck_shortlist=[dict(name="辅助主题", industry_codes=["S123457"])])
        self.assertIn("unaccounted_assisted", str(mod.validate_close(registry, snapshot=snapshot)))
        self.assertEqual(mod.validate_close(registry, snapshot=dict(snapshot, status="UNAVAILABLE")), [])
        record["covered_industries"] = ["S123456", "S123457"]
        self.assertEqual(mod.validate_close(registry, snapshot=snapshot), [])
        for change in (dict(industry_assessment=record["market_assessment"]), dict(industry_evidence_status="VERIFIED"),
                       dict(industry_evidence_status="INCOMPLETE"), dict(missing_evidence=""),
                       dict(covered_industries="S123456"), dict(covered_industries=["行业名"]),
                       dict(discovery_directions=["方向甲", "方向丙"])):
            scan["candidate_disposition_audit"] = [dict(record, **change)]
            self.assertTrue(mod.validate_close(registry), change)
        scan["candidate_disposition_audit"] = [dict(record, industry_evidence_status="INCOMPLETE", decision="INCOMPLETE")]
        self.assertEqual(mod.validate_close(registry), [])
        scan["candidate_disposition_audit"] = [record]
        record.update(industry_evidence_status="VERIFIED")
        record["supporting_evidence"].append(dict(kind="INDUSTRY", available_at=day+"T18:15:00+08:00",
                                                source="https://example.org/orders", finding="公告披露新增订单"))
        self.assertEqual(mod.validate_close(registry), [])
        record["supporting_evidence"][-1]["available_at"] = day+"T18:31:00+08:00"
        self.assertIn("industry_source_or_time_missing", str(mod.validate_close(registry)))

    def test_malformed_auxiliary_items_do_not_veto_or_hide_usable_items(self):
        day = "2026-10-14"
        registry = dict(scan_audit=freeze_sample(day, "a"*40), trade_date=day,
                        generated_at=day+"T18:31:00+08:00", trends=[])
        snapshot = dict(trade_date=day, status="COMPLETE", auxiliary_only=True, point_in_time_eligible=True,
                        sw3_independent_review_hints=[None, {}, {"industry_code": []}],
                        crosscheck_shortlist=[{}, {"name": "损坏", "industry_codes": None}])
        self.assertEqual(mod.validate_close(registry, snapshot=snapshot), [])
        snapshot["sw3_independent_review_hints"].append({"industry_code": "S123456"})
        self.assertIn("unaccounted_assisted_research:S123456", str(mod.validate_close(registry, snapshot=snapshot)))
        snapshot["sw3_independent_review_hints"] = None
        snapshot["crosscheck_shortlist"].append(dict(name="有效方向", industry_codes=["S123457"]))
        self.assertIn("unaccounted_assisted_research:有效方向", str(mod.validate_close(registry, snapshot=snapshot)))


if __name__ == "__main__":
    unittest.main()
