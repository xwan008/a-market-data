"""Post-freeze SW3 screening, coverage and recommendation-boundary regressions."""
import copy
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_sector_discovery import build as build_sectors
from build_theme_evidence import build, _current_catalog, _observations, _peers, _shortlist


def sample_data():
    day = "2026-10-09"
    latest = {"trade_date": day, "market_status": "closed", "stocks": {}}
    industry = {"companies": {}}
    structure = {"reference_trade_date": day, "companies": {}}
    sectors = (("S100101", "Test core industry", 4), ("S200101", "Related only", -3),
               ("S300101", "Unmapped hot", 0))
    for i in range(18):
        code = f"{i+1:06d}"
        ic, iname, change = sectors[i // 6]
        latest["stocks"][code] = {"price": 100 + change, "prev_close": 100,
                                  "change_pct": change, "confidence": "high"}
        industry["companies"][code] = {"mapping_status": "mapped", "industry_code": ic,
                                       "sw_level3_name": iname}
    catalog = {"schema_version": 1, "result_kind": "a_share_static_theme_industry_catalog",
               "catalog_version": "test-1", "catalog_as_of_date": day,
               "authority": "AUXILIARY_ONLY",
               "themes": [
                   {"theme_id": "test", "theme_name": "Test trend", "aliases": ["Test trend"],
                    "industries": [
                        {"code": "S100101", "name": "Test core industry", "role": "core"},
                        {"code": "S200101", "name": "Related only", "role": "related"}]},
                   {"theme_id": "weak", "theme_name": "Weak group", "aliases": ["Weak group"],
                    "industries": [
                        {"code": "S200101", "name": "Related only", "role": "core"}]}
               ]}
    _, audit, _ = build_sectors(latest, industry, structure)
    return latest, industry, structure, catalog, audit


def histories(latest):
    end = date.fromisoformat(latest["trade_date"])
    days = sorted((end - timedelta(days=i)).isoformat() for i in range(40)
                  if (end - timedelta(days=i)).weekday() < 5)[-25:]
    result = {}
    for c, q in latest["stocks"].items():
        bars = [dict(date=d, open=100, high=100, low=100, close=100, prev_close=100,
                     volume=100, volume_unit="shares", confidence="high") for d in days]
        bars[-1].update(close=q["price"], high=max(q["price"], 100), low=min(q["price"], 100),
                        volume=100 + 10 * q["change_pct"])
        result[c] = bars
    return result


def report(*data, history=None, **options):
    if history is None:
        history = histories(data[0])
    return build(*data, daily_history=history, **options)


def screening_samples(data, history):
    latest = data[0]
    _, samples, _ = _observations(history, latest["stocks"], latest["trade_date"])
    return samples


class ThemeEvidenceTests(unittest.TestCase):
    def test_single_sw3_source_no_extra_alerts_or_prior_decisions(self):
        data = sample_data()
        result = report(*data)
        self.assertEqual(result["schema_version"], 3)
        self.assertEqual(result["candidate_types"], ["SW_L3"])
        self.assertEqual(result["decision_authority"], "independent_model_research_only")
        self.assertTrue(result["no_trade_signal"] and result["auxiliary_only"])
        self.assertEqual(result["scan_summary"]["industry_universe_count"], 3)
        self.assertEqual(result["scan_summary"]["crosscheck_shortlist_count"], 1)
        self.assertEqual(result["scan_summary"]["crosscheck_limit"], 20)
        self.assertEqual({k for k, value in result.items() if isinstance(value, list)},
                         {"candidate_types", "crosscheck_shortlist"})
        lead, = result["crosscheck_shortlist"]
        self.assertEqual((lead["rank"], lead["industry_code"], lead["route"]),
                         (1, "S100101", "LAUNCH"))
        self.assertFalse(lead["automatic_trend_admission"])
        self.assertEqual(set(lead), {
            "industry_code", "industry_name", "rank", "route", "score", "own_score",
            "cooling_penalty", "peer_count", "agreeing_peer_count", "peer_bonus",
            "automatic_trend_admission",
        })
        self.assertEqual(lead["own_score"], lead["score"])
        # Coverage information and input order have no effect on selection.
        data[-1]["sectors"].reverse()
        data[-1]["discovery_coverage_audit"]["price_anchor_hints"] = [{"research_sw3_codes": ["S200101"]}]
        self.assertEqual(report(*data)["crosscheck_shortlist"], [lead])
        self.assertEqual(report(*data[:-1])["crosscheck_shortlist"], [lead])

    def test_zero_qualified_never_fills_and_limits_are_hard(self):
        data = sample_data()
        for q in data[0]["stocks"].values():
            q.update(price=100, change_pct=0)
        self.assertEqual(report(*data)["crosscheck_shortlist"], [])
        for limit in (0, -1, 21, 10.5):
            with self.assertRaisesRegex(ValueError, "invalid_review_limits"):
                report(*data, crosscheck_limit=limit)

    def test_cap_order_and_multiple_routes_use_one_slot_per_industry(self):
        latest, index, structure, cat, _ = sample_data()
        for i in range(120):
            for j in range(3):
                stock, code = f"{100000+3*i+j:06d}", f"S{4000+i:04d}01"
                change = 4 if i < 24 else -1
                latest["stocks"][stock] = dict(price=100+change, change_pct=change, confidence="high")
                index["companies"][stock] = dict(mapping_status="mapped", industry_code=code,
                                                  sw_level3_name=code)
        data = (latest, index, structure, cat)
        results = report(*data)
        self.assertGreater(results["scan_summary"]["qualified_before_limit"], 20)
        chosen = results["crosscheck_shortlist"]
        self.assertEqual([x["rank"] for x in chosen], list(range(1, 21)))
        self.assertEqual(len(set(x["industry_code"] for x in chosen)), 20)
        self.assertEqual([x["industry_code"] for x in chosen],
                         sorted(x["industry_code"] for x in chosen))
        self.assertTrue(any(x["industry_code"].startswith("S40") for x in chosen))
        index["companies"] = dict(reversed(index["companies"].items()))
        self.assertEqual(report(*data)["crosscheck_shortlist"], chosen)
        self.assertEqual(report(*data, crosscheck_limit=3)["crosscheck_shortlist"], chosen[:3])

    def test_missing_and_duplicate_sessions_do_not_bridge_or_backfill(self):
        data = sample_data()
        h = histories(data[0])
        h["000001"].pop(-3)
        lead, = report(*data, history=h)["crosscheck_shortlist"]
        self.assertEqual(lead["industry_code"], "S100101")
        self.assertNotIn("000001", screening_samples(data, h))
        h["000002"].append(h["000002"][-1].copy())
        self.assertEqual(report(*data, history=h)["crosscheck_shortlist"], [])
        with self.assertRaisesRegex(ValueError, "history_window_unavailable"):
            report(*data, history={})
        for rows in h.values():
            rows[:] = rows[:-6]
        with self.assertRaisesRegex(ValueError, "history_window_unavailable"):
            report(*data, history=h)

    def test_minimum_three_stocks_and_eighty_percent(self):
        data = sample_data()
        for i in range(4, 7):
            del data[1]["companies"][f"{i:06d}"]
        self.assertEqual(report(*data)["crosscheck_shortlist"][0]["industry_code"], "S100101")
        del data[1]["companies"]["000003"]
        self.assertEqual(report(*data)["crosscheck_shortlist"], [])

    def test_volume_lookback_is_prior_only_and_uses_valid_samples(self):
        data = sample_data()
        h = histories(data[0])
        for stock in list(h)[:6]:
            for bar in h[stock][:5]:
                bar["volume"] = 0
        lead, = report(*data, history=h)["crosscheck_shortlist"]
        self.assertEqual(lead["industry_code"], "S100101")
        self.assertEqual(screening_samples(data, h)["000001"]["volume"], 1.4)
        for stock in list(h)[:6]:
            h[stock][5]["volume"] = 0
        self.assertEqual(report(*data, history=h)["crosscheck_shortlist"], [])

    def test_ignore_future_bars_and_individual_momentum_labels(self):
        data = sample_data()
        before = report(*data)["crosscheck_shortlist"]
        h = histories(data[0])
        for c, bars in h.items():
            bars.append(dict(bars[-1], date="2026-10-12", close=1, volume=10**8))
            data[2]["companies"][c] = dict(data_status="verified", data_date=data[0]["trade_date"],
                                          phase_evidence={"return_3d_pct": -90, "return_5d_pct": -95})
        self.assertEqual(report(*data, history=h)["crosscheck_shortlist"], before)

    def test_no_single_stock_breakout_or_leader_is_required(self):
        data = sample_data()
        h = histories(data[0])
        for c in list(h)[:6]:
            h[c][-2]["high"] = 110  # All participants finish below the prior high.
        lead, = report(*data, history=h)["crosscheck_shortlist"]
        self.assertEqual(lead["industry_code"], "S100101")
        self.assertEqual(lead["route"], "LAUNCH")

    def test_launch_does_not_require_positive_cumulative_returns(self):
        data = sample_data()
        h = histories(data[0])
        for c in list(h)[:6]:
            h[c][-2].update(open=110, high=110, prev_close=110)
        lead, = report(*data, history=h)["crosscheck_shortlist"]
        for sample in list(screening_samples(data, h).values())[:6]:
            self.assertLess(sample["r3"], 0)
            self.assertLess(sample["r5"], 0)
        self.assertEqual(lead["route"], "LAUNCH")

    def test_continuation_can_qualify_without_a_fresh_launch(self):
        data = sample_data()
        h = histories(data[0])
        for c in list(h)[:6]:
            for j in range(5):
                h[c][j-5].update(prev_close=96+j, open=96+j, close=97+j, high=97+j, low=96+j)
            h[c][-1].update(close=100, volume=50)
            data[0]["stocks"][c].update(price=100, change_pct=0)
        lead, = report(*data, history=h)["crosscheck_shortlist"]
        self.assertEqual(lead["route"], "CONTINUATION")
        self.assertTrue(all(s["moves"][-1] == 0 for s in list(screening_samples(data, h).values())[:6]))

    def test_peer_union_excludes_self_duplicates_and_related(self):
        a, b, c, d = "S100101", "S100102", "S200101", "S300101"
        theme = {"industries": [{"code": i, "role": "core"} for i in (a, b, c)]
                               + [{"code": d, "role": "related"}]}
        peers = _peers([a, b, c, d], {"themes": [theme, theme]})
        self.assertEqual(peers[a], {b, c})
        self.assertEqual(peers[d], set())
        self.assertEqual(_peers([a, b], {"themes": []})[a], {b})

    def test_peer_bonus_cannot_rescue_a_failing_industry(self):
        # Ranking third of four on every factor gives 62.5 points. Three strong
        # siblings could push it over 65 only if the floor were applied too late.
        codes = [f"S10010{i}" for i in range(1, 5)]
        target = codes[2]
        rows = {}
        for i, c in enumerate(codes):
            rows[c] = dict.fromkeys("rs delta width volume vfit rs3 rs5 dd daysplus".split(), i)
            rows[c].update(launch=c == target, continuation=False, peer_ok=True,
                           stale=False)
        names = {c: c for c in codes}
        args = (rows, names, {"themes": []}, 20)
        self.assertEqual(_shortlist(*args), ([], 0))
        rows[target].update(rs=5, continuation=True)
        (lead,), n = _shortlist(*args)
        self.assertEqual(n, 1)
        self.assertEqual(lead["peer_bonus"], 3)
        self.assertEqual(lead["route"], "LAUNCH")
        rows[codes[0]]["peer_ok"] = rows[codes[1]]["peer_ok"] = False
        (lead,), _ = _shortlist(*args)
        self.assertEqual(lead["peer_bonus"], 0)
        rows[target]["stale"] = True
        (lead,), _ = _shortlist(*args)
        self.assertEqual(lead["cooling_penalty"], 4)

    def test_quote_date_coverage_and_alias_guards(self):
        data = sample_data()
        data[0]["market_status"] = "morning_session"
        with self.assertRaisesRegex(ValueError, "completed_market_session_required"):
            report(*data)
        data = sample_data()
        for c in ("000001", "000002"):
            data[0]["stocks"][c]["confidence"] = "invalid"
        with self.assertRaisesRegex(ValueError, "mapped_quote_coverage_below_90pct"):
            report(*data)
        data = sample_data()
        data[3]["themes"][1]["aliases"] = ["Test trend"]
        with self.assertRaisesRegex(ValueError, "alias_collision"):
            report(*data)

    def test_catalog_asof_future_and_retrospective_label(self):
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["catalog_as_of_date"] = "2026-10-11"
        with self.assertRaisesRegex(ValueError, "point_in_time_violation"):
            report(*data)
        retrospective = report(*data, retrospective=True)
        self.assertEqual(retrospective["status"], "RETROSPECTIVE_MAPPING_SMOKE")
        self.assertFalse(retrospective["point_in_time_eligible"])

    def test_strict_date_and_mapping_gates(self):
        data = list(sample_data())
        data[2] = copy.deepcopy(data[2])
        data[2]["reference_trade_date"] = "2026-10-08"
        with self.assertRaisesRegex(ValueError, "structure_date_mismatch"):
            report(*data)
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["themes"][0]["industries"][0]["name"] = "Invented"
        with self.assertRaisesRegex(ValueError, "catalog_industry_not_in_same_universe"):
            report(*data)
        data = list(sample_data())
        data[4] = copy.deepcopy(data[4])
        data[4]["trade_date"] = "2026-10-08"
        with self.assertRaisesRegex(ValueError, "sector_audit_date_or_coverage_mismatch"):
            report(*data)

    def test_same_count_does_not_mask_a_different_audit_universe(self):
        for patch in ({"id": "industry:S999999"}, {"name": "Different industry"}):
            data = sample_data()
            data[-1]["sectors"][0].update(patch)
            with self.assertRaisesRegex(ValueError, "sector_audit_date_or_coverage_mismatch"):
                report(*data)

    def test_catalog_does_not_become_handoff_or_apply_alias_scores(self):
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["authority"] = "PRIMARY"
        with self.assertRaisesRegex(ValueError, "catalog_cannot_be_authoritative"):
            report(*data)
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["themes"][0]["industries"].append(
            {"code": "S100101", "name": "Test core industry", "role": "core"})
        with self.assertRaisesRegex(ValueError, "catalog_invalid_industry_code"):
            report(*data)

    def test_applied_taxonomy_exactly_covers_published_industries(self):
        import json
        root = Path(__file__).resolve().parents[1]
        catalog = json.loads((root / "research/theme_industry_catalog.json").read_text(encoding="utf-8"))
        universe = json.loads((root / "data/low_risk/index.json").read_text(encoding="utf-8"))
        index = json.loads((root / "data/research/company_industry_index.json").read_text())
        names = {code: item["industry_name"] for code, item in universe["industries"].items()}
        groups = _current_catalog(catalog, index, names)["base_industry_groups"]
        codes = [industry["code"] for group in groups for industry in group["industries"]]
        self.assertEqual(len(groups), len({c[:5] for c in names}))
        self.assertEqual(len(set(codes)), len(codes))
        self.assertEqual(set(codes), set(universe["industries"]))
        self.assertEqual(len(catalog["themes"]), 17)
        for group in groups:
            self.assertEqual(group["sw_level2_code"][-2:], "00")
            self.assertEqual(group["industry_count"], len(group["industries"]))
            for industry in group["industries"]:
                self.assertEqual(industry["code"][1:5], group["sw_level2_code"][:4])
                self.assertEqual(industry["name"],
                                 universe["industries"][industry["code"]]["industry_name"])

    def test_weekly_membership_can_remove_and_add_industries_without_editing_themes(self):
        latest, index, structure, catalog, _ = sample_data()
        index["source"] = "swsresearch_sw2021"
        catalog["base_industry_groups"] = [{"industries": [{"code":"S200101"}]}]
        original = copy.deepcopy(catalog)
        for item in index["companies"].values():
            if item["industry_code"] == "S200101":
                item.update(industry_code="S400201", sw_level3_name="New")
            item["sw_level2_code"] = item["industry_code"][:5]
            item["sw_level2_name"] = item["sw_level2_code"] + " parent"
        _, audit, _ = build_sectors(latest, index, structure)
        snapshot = report(latest, index, structure, catalog, audit)
        self.assertEqual(snapshot["scan_summary"]["taxonomy_covered_level3_industries"], 3)
        self.assertEqual(snapshot["scan_summary"]["themes_evaluated"], 1)
        self.assertEqual(catalog, original)

    def test_taxonomy_missing_duplicate_and_misplaced_industry_fail_closed(self):
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        baseline = [
            {"group_id": f"sw_l2_{prefix}", "group_name": label,
             "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": prefix+"00",
             "industry_count": 1,
             "industries": [{"code": sector, "name": name, "role": "core"}]}
            for prefix, sector, name, label in [
                ("1001", "S100101", "Test core industry", "test base"),
                ("2001", "S200101", "Related only", "related base"),
                ("3001", "S300101", "Unmapped hot", "unmapped base"),
            ]
        ]
        data[3]["base_industry_groups"] = baseline[:-1]
        with self.assertRaisesRegex(ValueError, "taxonomy_incomplete_level3_coverage"):
            report(*data)
        data[3]["base_industry_groups"] = copy.deepcopy(baseline)
        data[3]["base_industry_groups"][1]["group_id"] = "sw_l2_1001"
        with self.assertRaisesRegex(ValueError, "taxonomy_invalid_group_identity"):
            report(*data)
        data[3]["base_industry_groups"] = copy.deepcopy(baseline)
        data[3]["base_industry_groups"][2]["sw_level2_code"] = "100100"
        with self.assertRaisesRegex(ValueError, "taxonomy_code_hierarchy_mismatch"):
            report(*data)

    def test_assisted_discovery_requires_same_independent_evidence_review(self):
        protocol = (Path(__file__).resolve().parents[1] /
                    "skill/TREND_REGISTRY_PROTOCOL.md").read_text(encoding="utf-8")
        self.assertIn("唯一程序推荐，按申万三级行业去重，最多20个，可为空", protocol)
        self.assertIn("辅助线索与独立发现采用同一研究标准", protocol)
        self.assertIn("candidate_disposition_audit", protocol)
        self.assertIn("不得因其来自辅助发现", protocol)

    def test_auxiliary_shortlist_follows_independent_discovery(self):
        protocol = (Path(__file__).resolve().parents[1]
                    / "skill/TREND_REGISTRY_PROTOCOL.md").read_text(encoding="utf-8")
        close = protocol.split("### 1.2 ", 1)[1].split("### 1.3 ", 1)[0]
        self.assertLess(close.index("独立发现"), close.index("crosscheck_shortlist"))
        self.assertIn("冻结后读取同日", close)
        self.assertIn("仅是辅助优先级，非Gate", close)
        self.assertIn("不为补漏预留名额", close)
        self.assertIn("覆盖全量申万三级行业客观数据", protocol)
        self.assertIn("不读取概念板块成员名单", protocol)
        self.assertIn("不能因旧池或热门板块限制扫描范围", protocol)
        self.assertIn("状态不是必须逐级经过的机械序列", protocol)


if __name__ == "__main__":
    unittest.main()
