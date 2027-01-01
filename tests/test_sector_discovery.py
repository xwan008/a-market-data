import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_sector_discovery import MEMBER_FILE, _add_external_coverage, build, write_member_daily
from build_trend_model_input import expected_objective, unpack, write_model_input


def inputs():
    trade_date = "2026-10-09"
    latest = {"trade_date": trade_date, "market_status": "closed", "stocks": {}}
    industry = {"companies": {}}
    structure = {"reference_trade_date": trade_date, "companies": {}}
    for i in range(12):
        code = f"{i+1:06d}"
        is_hot = i < 6
        latest["stocks"][code] = {"change_pct": 3 if is_hot else -1, "confidence": "high"}
        industry["companies"][code] = {
            "mapping_status": "mapped", "industry_code": "S100101" if is_hot else "S200101",
            "sw_level3_name": "Sample hot" if is_hot else "Sample weak"}
        structure["companies"][code] = {
            "data_status": "verified", "data_date": trade_date,
            "phase_evidence": {"return_3d_pct": 4 if is_hot else -2,
                               "return_5d_pct": 2 if is_hot else -3,
                               "volume_ratio_1d": 1.8 if is_hot else .8}}
    return latest, industry, structure


class SectorDiscoveryTests(unittest.TestCase):
    def dynamic_fixture(self):
        latest, industry, structure = inputs()
        end = date.fromisoformat(latest["trade_date"])
        days = [(end - timedelta(days=i)).isoformat() for i in reversed(range(26))]
        history = {}
        for code in latest["stocks"]:
            hot = int(code) <= 6
            price = 100.0
            rows = []
            for i, day in enumerate(days):
                price *= (1.03 if hot and i >= 24 else .98 if hot else 1.0)
                rows.append({"date": day, "close": price, "high": price * 1.001,
                             "low": price * .999, "volume": 100,
                             "volume_unit": "shares"})
            # Future information must never enter the as-of sequence.
            rows.append({"date": "2026-10-12", "close": 99999, "volume": 1e9})
            history[code] = rows
        for code in list(latest["stocks"])[:6]:
            structure["companies"][code]["phase_evidence"].update(
                return_3d_pct=1, return_5d_pct=-4)
        return latest, industry, structure, history, days

    def test_member_file_is_addressable_from_the_unranked_scan(self):
        latest, index, structure, history, days = self.dynamic_fixture()
        index["companies"]["000001"]["name"] = "样本"
        _, audit, members = build(latest, index, structure, daily_history=history)
        with tempfile.TemporaryDirectory() as root:
            source, view = Path(root) / "audit.json", Path(root) / "view.jsonl"
            source.write_text(json.dumps(audit), encoding="utf-8")
            write_model_input(source, view, chunk_size=1)
            meta, *parts = map(json.loads, view.read_text(encoding="utf-8").splitlines())
            path = Path(root) / MEMBER_FILE
            write_member_daily(path, latest["trade_date"], members, index["companies"])
            lines = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        header = lines[0]
        self.assertEqual(header["dates"], days[-5:])
        self.assertEqual(header["trade_date"], latest["trade_date"])
        self.assertEqual(len(lines), audit["industry_count"] + 1)
        self.assertEqual(meta["trade_date"], header["trade_date"])
        self.assertEqual(len(parts), audit["industry_count"])
        for part in parts:
            industry, = unpack(part["industries"])
            self.assertEqual([d["trade_date"] for d in unpack(part["daily_observations"])],
                             header["dates"])
            metadata = industry["daily_structure_metadata"]
            row = lines[metadata["member_line"] - 1]
            self.assertEqual(row["industry_id"], industry["id"])
            self.assertEqual(len(row["members"]), industry["member_count"])
            self.assertEqual(set(row), {"industry_id", "members"})
            self.assertFalse({"score", "channels", "reason", "overlaps_with"} & industry.keys())
        code, name, series = lines[1]["members"][0]
        self.assertEqual((code, name), ("000001", "样本"))
        self.assertEqual(len(series), 5)
        last = dict(zip(header["day_columns"], series[-1]))
        self.assertEqual(last["return_pct"], 3)
        self.assertEqual(last["excess_vs_market_pct"], 2)
        self.assertEqual(last["volume_ratio_20d"], 1.8)
        self.assertEqual(last["prior_high"], history[code][-3]["high"])
        self.assertEqual(last["prior_low"], history[code][-3]["low"])
        self.assertEqual(last["close"], history[code][-2]["close"])

    def test_member_file_rolls_across_weekend_and_replaces_same_day(self):
        latest, index, structure, history, days = self.dynamic_fixture()
        friday, monday = days[-1], "2026-10-12"
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / MEMBER_FILE
            for day, expected in ((friday, days[-5:]), (monday, days[-4:] + [monday])):
                latest["trade_date"] = structure["reference_trade_date"] = day
                for stock in structure["companies"].values():
                    stock["data_date"] = day
                _, audit, members = build(latest, index, structure, daily_history=history)
                write_member_daily(path, day, members, index["companies"])
                header, *rows = map(json.loads, path.read_text(encoding="utf-8").splitlines())
                self.assertEqual(header["dates"], expected)
                self.assertEqual(header["trade_date"], day)
                self.assertEqual(len(rows), audit["industry_count"])
                close = header["day_columns"].index("close")
                for row in rows:
                    for code, _, series in row["members"]:
                        self.assertEqual(len(series), 5)
                        self.assertEqual([d[close] for d in series],
                                         [r["close"] for r in history[code] if r["date"] in expected])
            previous = path.read_bytes()
            write_member_daily(path, monday, members, index["companies"])
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(Path(root).iterdir()), [path])

    def test_member_drawdown_recovery_and_gap_reset(self):
        latest, index, structure, history, days = self.dynamic_fixture()
        for row, value in zip(history["000001"][-6:-1], [100, 90, 95, 100, 102]):
            row.update(close=value, high=value+1, low=value-1)
        history["000002"][-4]["confidence"] = "invalid"
        _, _, members = build(latest, index, structure, daily_history=history)
        stocks = members["industries"]["industry:S100101"]
        self.assertEqual([x.drawdown_pct for x in stocks["000001"]], [0, -10, -5, 0, 0])
        self.assertEqual([x.rebound_pct for x in stocks["000001"]], [0, 0, 5.556, 11.111, 0])
        gap = stocks["000002"]
        self.assertIsNone(gap[2].drawdown_pct)
        self.assertIsNone(gap[3].return_pct)
        self.assertIsNone(gap[3].prior_high)
        self.assertEqual(gap[3].rebound_pct, 0)

    def test_member_prices_do_not_bridge_duplicate_or_missing_sessions(self):
        latest, index, structure, history, _ = self.dynamic_fixture()
        history["000005"].append(history["000005"][-3].copy())
        del history["000006"][-2]
        _, _, members = build(latest, index, structure, daily_history=history)
        stocks = members["industries"]["industry:S100101"]
        self.assertIsNone(stocks["000005"][-2].close)
        self.assertIsNone(stocks["000005"][-1].prior_high)
        self.assertIsNone(stocks["000006"][-1].close)
        self.assertIsNone(stocks["000006"][-1].drawdown_pct)

    def test_dynamic_series_exposes_turnaround_without_changing_summary(self):
        latest, industry, structure, history, days = self.dynamic_fixture()
        old_snap, old_audit, _ = build(latest, industry, structure)
        snap, audit, _ = build(latest, industry, structure, daily_history=history)
        hot = next(r for r in audit["sectors"] if r["id"] == "industry:S100101")
        before = next(r for r in old_audit["sectors"] if r["id"] == hot["id"])
        self.assertEqual(hot["median_5d_pct"], -4)
        self.assertEqual({k: v for k, v in hot.items() if k != "daily_structure"},
                         {k: v for k, v in before.items() if k != "daily_structure"})
        self.assertEqual(snap["scan_audit"], old_snap["scan_audit"])
        evidence = hot["daily_structure"]
        self.assertEqual(evidence["status"], "COMPLETE")
        self.assertEqual(evidence["role"], "OBJECTIVE_EVIDENCE_ONLY")
        series = evidence["series"]
        self.assertEqual([r["trade_date"] for r in series], days[-5:])
        self.assertEqual(series[-3]["median_1d_pct"], -2.0)
        self.assertEqual(series[-2]["median_1d_pct"], 3.0)
        self.assertEqual(series[-2]["relative_1d_vs_market_median_pct"], 1.5)
        self.assertEqual(series[-2]["advance_ratio"], 1.0)
        self.assertEqual(series[-2]["median_volume_ratio_vs_prior_20d"], 1.0)
        self.assertEqual(series[-2]["close_above_prior_day_high_count"], 6)
        self.assertEqual(series[-3]["close_below_prior_day_low_count"], 6)
        self.assertEqual(series[-1]["median_1d_pct"], hot["median_1d_pct"])
        self.assertEqual(series[-1]["relative_1d_vs_market_median_pct"],
                         hot["relative_1d_vs_market_median_pct"])
        self.assertEqual(series[-1]["median_volume_ratio_vs_prior_20d"], 1.8)
        self.assertFalse(audit["daily_structure_contract"]["affects_scores_or_state"])

    def test_missing_history_stays_partial_and_does_not_bridge_sessions(self):
        latest, industry, structure, history, days = self.dynamic_fixture()
        for code in ("000001", "000002"):
            history[code] = [r for r in history[code] if r["date"] != days[-3]]
        _, audit, _ = build(latest, industry, structure, daily_history=history)
        hot = next(r for r in audit["sectors"] if r["id"] == "industry:S100101")
        evidence = hot["daily_structure"]
        self.assertEqual(evidence["status"], "PARTIAL")
        series = evidence["series"]
        self.assertEqual(series[-2]["return_sample_size"], 4)
        self.assertIsNone(series[-2]["median_1d_pct"])
        self.assertIsNone(series[-2]["advance_ratio"])
        self.assertIsNone(series[-2]["market_median_1d_pct"])
        self.assertEqual(series[-2]["prior_range_sample_size"], 4)
        self.assertEqual(series[-1]["return_sample_size"], 6)
        _, no_history, _ = build(latest, industry, structure)
        row = next(r for r in no_history["sectors"] if r["id"] == hot["id"])
        self.assertEqual(row["daily_structure"]["status"], "PARTIAL")
        self.assertEqual(len(row["daily_structure"]["series"]), 1)

    def test_protocol_requires_dynamic_evidence_not_cumulative_return_gate(self):
        protocol = (Path(__file__).resolve().parents[1]
                    / "skill/TREND_REGISTRY_PROTOCOL.md").read_text(encoding="utf-8")
        self.assertIn("动态延续性优先", protocol)
        self.assertIn("3日、5日累计收益与累计上涨广度只作历史背景", protocol)
        self.assertIn("若暂不看3/5日累计收益正负", protocol)
        self.assertIn("D1以来的逐日演变为重点", protocol)
        self.assertIn("不得把D2机械绑定候选或把D3当作常规确认日", protocol)
        self.assertIn("不能将空值视作零", protocol)
        self.assertIn("辅助字段仅提供客观研究证据；发布资格和优先级按第3、4节判断", protocol)

    def test_missing_historical_participation_does_not_invent_breadth(self):
        latest, industry, structure = inputs()
        for code in ("000001", "000002"):
            structure["companies"][code]["phase_evidence"]["return_3d_pct"] = None
            structure["companies"][code]["phase_evidence"]["return_5d_pct"] = None
        _, audit, _ = build(latest, industry, structure)
        hot = next(x for x in audit["sectors"] if x["id"] == "industry:S100101")
        self.assertEqual(hot["usable_3d_count"], 4)
        self.assertIsNone(hot["breadth_3d"])
        self.assertIsNone(hot["breadth_5d"])

    def test_sw3_scan_reports_complete_objective_coverage(self):
        snap, audit, _ = build(*inputs())
        self.assertEqual(snap["status"], "COMPLETE")
        self.assertEqual(audit["industry_count"], 2)
        self.assertEqual(audit["scan_scope"], "MAPPED_SW_LEVEL3_ONLY")
        self.assertEqual(snap["scan_audit"]["scan_scope"], "MAPPED_SW_LEVEL3_ONLY")
        self.assertEqual(audit["equity_universe_scope"], "SH_SZ_MAIN_BOARD_A_SHARES")
        self.assertEqual(audit["excluded_equity_boards"], ["CHINEXT", "STAR", "BSE"])
        self.assertEqual(audit["benchmark_scope"], "VALID_QUOTED_MAPPED_MAIN_BOARD_STOCKS")
        self.assertEqual(snap["scan_audit"]["equity_universe_scope"], audit["equity_universe_scope"])
        self.assertEqual(len(audit["sectors"]), audit["industry_count"])
        self.assertTrue(all(x["kind"] == "industry" for x in audit["sectors"]))
        self.assertNotIn("concept_count", audit)
        self.assertNotIn("concept_coverage_status", audit)
        self.assertNotIn("coverage_limitations", snap)
        hot = next(x for x in audit["sectors"] if x["id"] == "industry:S100101")
        self.assertEqual(hot["breadth_3d"], 1.0)
        self.assertEqual(hot["breadth_5d"], 1.0)
        self.assertEqual(hot["usable_3d_count"], 6)
        self.assertEqual(hot["usable_5d_count"], 6)
        self.assertEqual(hot["name"], "Sample hot")
        self.assertTrue(snap["no_trade_signal"])
        self.assertEqual(snap["discovery_role"]["mode"], "AUXILIARY_EVIDENCE_ONLY")
        self.assertEqual(snap["discovery_role"]["primary_research"],
                         "independent_full_market_research")
        self.assertFalse(snap["discovery_role"]["may_set_new_position_priority"])
        self.assertFalse(snap["discovery_role"]["may_determine_trend_state"])
        self.assertFalse(snap["discovery_role"]["may_override_independent_existing_trend"])
        self.assertFalse(snap["discovery_role"]["missing_discovery_blocks_primary_research"])

    def test_protocol_separates_model_selection_and_program_ranking(self):
        protocol = (Path(__file__).resolve().parents[1]
                    / "skill/TREND_REGISTRY_PROTOCOL.md").read_text(encoding="utf-8")
        self.assertIn("模型独立发现 → 有效三级行业连续复核 → 合并判断、校验发布", protocol)
        self.assertIn("模型决定趋势和入选名单", protocol)
        ranking = protocol.split("### 3.6 ", 1)[1].split("## 4.", 1)[0]
        self.assertIn("`scripts/trend_priority.py` 只比较第3.3节已选方向", ranking)
        self.assertIn("不删减或补入方向", ranking)
        self.assertIn("`priority_rank` 与交接 `signals[].rank` 从1连续对应", ranking)
        self.assertIn("不排除模型已发现的方向", protocol)
        self.assertIn("crosscheck_shortlist", protocol)
        self.assertIn("既定沪深主板股票池", protocol)
        self.assertIn("full_market_scan_completed", protocol)
        self.assertIn("不包含创业板、科创板、北交所", protocol)
        self.assertIn("不足时披露缺口", protocol)

    def test_stock_routing_requires_independent_industry_confirmation(self):
        root = Path(__file__).resolve().parents[1] / "skill"
        protocol = (root / "TREND_REGISTRY_PROTOCOL.md").read_text(encoding="utf-8")
        buy = (root / "TREND_BUY_CANONICAL.md").read_text(encoding="utf-8")
        routing = (root / "TREND_HANDOFF_ROUTING_OVERRIDE.md").read_text(encoding="utf-8")
        intraday = (root / "INTRADAY_FOCUS_PROTOCOL.md").read_text(encoding="utf-8")
        # Research reviews the surge promptly but a deadline never forces
        # confirmation. The formal stock route is narrower than the registry.
        self.assertIn("### 2.2 本轮机会的D1/D2/D3验证", protocol)
        self.assertIn("D1/D2未确认则必须选择", protocol)
        self.assertIn("不再推进D3", protocol)
        self.assertIn("NOT_CONFIRMED", protocol)
        eligibility = protocol.split("### 3.3 ", 1)[1].split("### 3.4 ", 1)[0]
        self.assertIn("每个入选方向只含合格行业", eligibility)
        self.assertIn("signals=[]", protocol)
        self.assertIn("market_environment_source", protocol)
        # Domain descriptions may name industries as examples; guard the
        # decision rule rather than matching forbidden words in general prose.
        self.assertIn("合格行业须当轮 `market_state=趋势确认`、`benefit_level=CORE/DIRECT` 且具备独立确认审计", eligibility)
        # The formal protocol has one durable industry lifecycle rule,
        # not launch-time patches or a second layer of display exceptions.
        self.assertIn("三级行业独立D1–D3", protocol)
        self.assertIn("**存量行业连续承接**", protocol)
        self.assertIn("`in_new_position_priority`", eligibility)
        self.assertIn("期限内未确认行业按真实有效收盘推进剩余期限", protocol)
        self.assertIn("曾确认行业冻结首次验证结论", protocol)
        self.assertIn("修复限三个交易日", protocol)
        self.assertIn("修复到期", eligibility)
        self.assertIn("只读取 `active_industry_input.json` 作为模型研究输入", protocol)
        self.assertIn("原始文件及脚本只供程序直接使用、不回显", protocol)
        self.assertIn("产物与健康度结果独立", protocol)
        self.assertNotIn("再核验其此前退出", protocol)
        self.assertNotIn("退出后重启D1", protocol)
        self.assertIn("active_industries", protocol)
        self.assertIn("industry_review_phase", protocol)
        self.assertIn("priority_exclusion_reason", protocol)
        self.assertNotIn("theme_market_state", protocol)
        self.assertIn("industry_display_names", protocol)
        self.assertIn("industry_health", eligibility)
        self.assertNotIn("theme_health", protocol)
        self.assertIn("冻结历史阶段、结论与日期", protocol)
        for obsolete in ("SW3_V1", "SW3_NOT_ACTIVATED",
                         "11月23日同日完全交接", "正式报告必须无缝展示",
                         "当前正式合同已切换", "正式收盘基线前向切换",
                         "11月24日18:30"):
            self.assertNotIn(obsolete, protocol)
        self.assertIn("NO_ELIGIBLE_CONFIRMED_TREND", buy)
        self.assertIn("交接范围由[趋势榜主协议](TREND_REGISTRY_PROTOCOL.md)第3.3节确定", routing)
        self.assertIn("scripts/validate_trend_publication_pair.py", routing)
        self.assertIn("不以趋势榜名次或分数加权", buy)
        self.assertIn("不得通过人工alias", routing)
        self.assertIn("只接收同日期已确认且直接受益的申万三级行业", buy)
        self.assertIn("不读取旧买点榜", intraday)
        self.assertIn("不能称空榜或沿用旧候选", intraday)
        self.assertIn("上一实际交易日", intraday)
        # Reject legacy descriptions that silently restore old permissions.
        for obsolete in (
            "仅候选/确认连续复核",
            "接口字段、行业路由、排序与资格均保持不变",
            "不改变T等级、市场状态、优先级、配对/迁移校验或发布硬Gate",
            "2026年10月机器人示例",
        ):
            self.assertNotIn(obsolete, protocol)

    def test_missing_mapped_stock_quotes_still_fail_coverage_gate(self):
        latest, index, structure = inputs()
        del latest["stocks"]["000001"]
        del latest["stocks"]["000002"]
        with self.assertRaisesRegex(ValueError, "mapped_quote_coverage_below_90pct"):
            build(latest, index, structure)

    def test_scan_produces_only_objective_observations_and_coverage(self):
        snap, audit, _ = build(*inputs())
        self.assertEqual(snap["schema_version"], 3)
        self.assertEqual(set(snap), {
            "schema_version", "result_kind", "trade_date", "generated_at", "status",
            "no_trade_signal", "audit_path", "scan_audit", "discovery_role",
            "discovery_coverage_audit", "all_industry_metrics", "handoff_routing_reference",
        })
        self.assertEqual(snap["all_industry_metrics"],
                         "data/research/sector_discovery_audit.json#sectors")
        self.assertEqual(expected_objective(audit),
                         dict(snap["scan_audit"], sectors=audit["sectors"]))
        self.assertEqual(audit, dict(snap["scan_audit"], sectors=audit["sectors"],
                                    discovery_coverage_audit=snap["discovery_coverage_audit"]))

    def test_full_scan_keeps_all_industries_independent_of_shortlist_limit(self):
        latest, index, structure = inputs()
        for i in range(25):
            for j in range(6):
                code = f"{100000 + 6 * i + j:06d}"
                latest["stocks"][code] = {"change_pct": 5 if i % 2 else -2, "confidence": "high"}
                index["companies"][code] = {
                    "mapping_status": "mapped", "industry_code": f"S{3000 + i:04d}01",
                    "sw_level3_name": f"Industry {i}"}
        snap, audit, _ = build(latest, index, structure)
        ids = [row["id"] for row in audit["sectors"]]
        expected = {"industry:" + x["industry_code"] for x in index["companies"].values()}
        self.assertEqual(len(ids), 27)
        self.assertEqual(ids, sorted(expected))
        self.assertEqual(snap["scan_audit"]["industry_count"], len(ids))

    def test_sw2_classification_includes_all_siblings_regardless_of_strength(self):
        latest, index, structure = inputs()
        for i in range(13, 18):
            code = f"{i:06d}"
            latest["stocks"][code] = {"change_pct": -0.6, "confidence": "high"}
            index["companies"][code] = {"mapping_status": "mapped",
                "industry_code": "S100102", "sw_level3_name": "Related classification weak"}
            structure["companies"][code] = {
                "data_status": "verified", "data_date": latest["trade_date"],
                "phase_evidence": {"return_3d_pct": -1, "return_5d_pct": -2,
                                   "volume_ratio_1d": .7}}
        snap, audit, _ = build(latest, index, structure)
        parents = snap["discovery_coverage_audit"]["sw2_parent_reviews"]
        siblings = next(x for x in parents if x["sw_level2_code"] == "100100")
        self.assertTrue(siblings["classification_only"])
        self.assertEqual(siblings["sw3_codes"], ["S100101", "S100102"])
        self.assertEqual(audit["industry_count"], 3)

    def test_snapshot_must_match_completed_trade_date(self):
        latest, index, structure = inputs()
        structure["reference_trade_date"] = "2026-10-08"
        with self.assertRaisesRegex(ValueError, "date_mismatch"):
            build(latest, index, structure)
        structure["reference_trade_date"] = "2026-10-09"
        latest["market_status"] = "trading"
        with self.assertRaisesRegex(ValueError, "completed_market_session"):
            build(latest, index, structure)

    def test_three_or_four_stock_industries_remain_visible_as_small_samples(self):
        for remaining in (3, 4):
            latest, index, structure = inputs()
            for code in ("000004", "000005", "000006")[:6 - remaining]:
                del index["companies"][code]
            snap, audit, _ = build(latest, index, structure)
            hot = next(r for r in audit["sectors"] if r["name"] == "Sample hot")
            self.assertEqual(hot["member_count"], remaining)
            self.assertEqual(hot["sample_quality"], "SMALL_SAMPLE")
            self.assertEqual(hot["usable_count"], remaining)
            self.assertEqual(hot["median_1d_pct"], 3)
            self.assertFalse(snap["discovery_role"]["may_determine_trend_state"])

    def test_small_sample_still_requires_quote_coverage(self):
        latest, index, structure = inputs()
        for code in ("000005", "000006"):
            del index["companies"][code]
        del latest["stocks"]["000004"]
        _, audit, _ = build(latest, index, structure)
        hot = next(r for r in audit["sectors"] if r["name"] == "Sample hot")
        self.assertEqual(hot["sample_quality"], "INSUFFICIENT")
        self.assertEqual(hot["coverage"], .75)

    def test_low_sample_does_not_create_false_confirmed_sector(self):
        latest, index, structure = inputs()
        for key in list(index["companies"]):
            if int(key) < 6:
                del index["companies"][key]
        snap, audit, _ = build(latest, index, structure)
        hot = next(r for r in audit["sectors"] if r["name"] == "Sample hot")
        self.assertEqual(hot["sample_quality"], "LOW_SAMPLE")
        self.assertEqual(hot["member_count"], 1)
        self.assertFalse(snap["discovery_role"]["may_determine_trend_state"])

    def test_coverage_keeps_sources_and_gaps_without_nominating_industries(self):
        latest, index, structure = inputs()
        for i in range(1, 7):
            latest["stocks"][f"{i:06d}"]["change_pct"] = -.2
        for i in range(7, 13):
            latest["stocks"][f"{i:06d}"]["change_pct"] = -4
        snap, audit, _ = build(latest, index, structure)
        coverage = snap["discovery_coverage_audit"]
        self.assertEqual({k for k,v in coverage.items() if isinstance(v, list)},
                         {"sw2_parent_reviews", "price_anchor_hints", "data_gaps"})
        self.assertEqual(set(coverage["counts"]), {"sw2_groups", "official_indices",
                                                  "index_discrepancies", "price_anchors"})
        self.assertEqual(len(coverage["sw2_parent_reviews"]), 2)
        self.assertEqual(len(coverage["data_gaps"]), 2)
        self.assertEqual(coverage, audit["discovery_coverage_audit"])
        self.assertEqual(coverage["sw2_feed_status"], "UNAVAILABLE_NO_VERIFIED_SOURCE")
        self.assertEqual(coverage["price_feed_status"], "UNAVAILABLE_NO_VERIFIED_SOURCE")

    def test_bad_optional_feed_does_not_remove_objective_data_or_other_feed(self):
        snapshot, audit, _ = build(*inputs())
        before = expected_objective(audit)
        with tempfile.TemporaryDirectory() as tmp:
            indices, prices = Path(tmp) / "sw2.json", Path(tmp) / "prices.json"
            indices.write_text(json.dumps({
                "schema_version": 1, "source": "test", "as_of_trade_date": audit["trade_date"],
                "indices": [{"sw_level2_code": "100100", "source": "test",
                             "quote_at": "2026-10-09T16:00:00+08:00", "return_1d_pct": 1.0}]}))
            prices.write_text("{")
            with patch("builtins.print") as warning:
                _add_external_coverage(snapshot, audit, indices, prices)
            self.assertIn("Ignoring invalid anchors", warning.call_args.args[0])
        self.assertEqual(before, expected_objective(audit))
        coverage = audit["discovery_coverage_audit"]
        self.assertEqual(snapshot["discovery_coverage_audit"], coverage)
        self.assertEqual(coverage["counts"]["official_indices"], 1)
        self.assertEqual(coverage["price_anchor_hints"], [])
        self.assertTrue(coverage["data_gaps"])

    def test_external_coverage_quotes_have_strict_cutoff(self):
        latest, index, structure = inputs()
        sw2 = {"schema_version": 1, "source": "test feed",
               "as_of_trade_date": "2026-10-09", "indices": [
                   {"sw_level2_code": "100100", "return_1d_pct": 4,
                    "quote_at": "2026-10-09T15:00:00+08:00", "source": "test index source"}]}
        anchors = {"schema_version": 1, "source": "test feed",
                   "as_of_trade_date": "2026-10-09", "anchors": [
                       {"anchor_id": "test", "instrument": "test contract", "market": "test market",
                        "price_basis": "close", "quote_at": "2026-10-09T15:00:00+08:00",
                        "price": 100, "unit": "test unit", "change_5d_pct": 3,
                        "research_sw3_codes": ["S200101"], "source": "test source"}]}
        snap, _, _ = build(latest, index, structure, sw2_indices=sw2, price_anchors=anchors)
        result = snap["discovery_coverage_audit"]
        self.assertEqual(result["counts"]["official_indices"], 1)
        self.assertEqual(result["counts"]["price_anchors"], 1)
        self.assertTrue(result["price_anchor_hints"][0]["price_vs_equity_divergence"])
        self.assertFalse(result["price_anchor_hints"][0]["beneficiary_verified"])
        sw2["indices"][0]["quote_at"] = "2026-10-09T19:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "indices_invalid"):
            build(latest, index, structure, sw2_indices=sw2, price_anchors=anchors)
        sw2["indices"][0]["quote_at"] = "2026-10-09T15:00:00+08:00"
        anchors["as_of_trade_date"] = "2026-10-10"
        with self.assertRaisesRegex(ValueError, "future_data"):
            build(latest, index, structure, sw2_indices=sw2, price_anchors=anchors)


if __name__ == "__main__":
    unittest.main()
