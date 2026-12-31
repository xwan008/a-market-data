import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_sector_discovery import build as build_sectors
from build_theme_evidence import build, _theme_metrics, _crosscheck_shortlist, _current_catalog


def sample_data():
    day = "2026-10-09"
    latest = {"trade_date": day, "market_status": "closed", "stocks": {}}
    industry = {"companies": {}}
    structure = {"reference_trade_date": day, "companies": {}}
    for i in range(18):
        code = f"{i+1:06d}"
        if i < 6:
            ic, iname, change, r3, r5 = "S100101", "Test core industry", 4, 6, 4
        elif i < 12:
            ic, iname, change, r3, r5 = "S200101", "Related only", -3, -4, -2
        else:
            ic, iname, change, r3, r5 = "S300101", "Unmapped hot", 3, 4, 3
        latest["stocks"][code] = {"change_pct": change, "confidence": "high"}
        industry["companies"][code] = {"mapping_status": "mapped", "industry_code": ic,
                                      "sw_level3_name": iname}
        structure["companies"][code] = {
            "data_status": "verified", "data_date": day,
            "phase_evidence": {"return_3d_pct": r3, "return_5d_pct": r5,
                               "volume_ratio_1d": 1.5}}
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
    audit = {
        "trade_date": day, "industry_count": 3,
        "sectors": [
            {"kind": "industry", "id": "industry:S300101", "name": "Unmapped hot",
             "channels": ["STRONG"], "score": 5.1, "sample_quality": "OK",
             "member_count": 6, "median_1d_pct": 3,
             "advance_ratio": 1,
             "relative_1d_vs_market_median_pct": 3.0},
            {"kind": "industry", "id": "industry:S100101", "name": "Test core industry",
             "channels": ["STRONG"], "score": 6, "sample_quality": "OK",
             "member_count": 6, "median_1d_pct": 4,
             "advance_ratio": 1,
             "relative_1d_vs_market_median_pct": 4.0}
        ]
    }
    return latest, industry, structure, catalog, audit


class ThemeEvidenceTests(unittest.TestCase):
    def test_pooled_theme_metrics_are_independent_of_industry_order(self):
        groups = {"large": set("abcde"), "small": set("fg")}
        features = {c: {"r1": v, "r3": 2*v, "r5": 3*v, "volume": 1}
                    for c, v in zip("abcdefg", [1, 2, 3, 4, 5, -2, -1])}
        results = []
        for order in (["large", "small"], ["small", "large"]):
            theme = {"theme_id": "mix", "theme_name": "Mixed",
                     "industries": [{"code": c, "role": "core"} for c in order]}
            row = _theme_metrics(theme, groups, features, 0)
            for n in (1, 3, 5):
                self.assertEqual(row[f"breadth_{n}d"], .7143)
            self.assertEqual([row[f"median_return_{n}d_pct"] for n in (1, 3, 5)], [2, 4, 6])
            sub = {r["code"]: r for r in row["core_industries"]}
            self.assertIsNone(sub["small"]["median_return_3d_pct"])
            self.assertEqual(sub["large"]["median_return_3d_pct"], 6)
            row["evidence_group_type"] = "RESEARCH_THEME"
            lead, = _crosscheck_shortlist(None, groups, [row], [], features, 0, .5)
            results.append((lead["score"], lead["median_return_3d_pct"], lead["median_return_5d_pct"]))
        self.assertEqual(results[0], results[1])

    def test_shortlist_keeps_theme_and_industry_coverage_separate(self):
        latest, index, structure, catalog, _ = sample_data()
        industries = catalog["themes"][0]["industries"]
        industries.append({"code": "S300101", "name": "Unmapped hot", "role": "core"})
        # 8/12 usable 3d returns, 7/12 usable 5d returns. The second core
        # industry alone has insufficient history for either horizon.
        for i in range(13, 19):
            code = f"{i:06d}"
            latest["stocks"][code]["change_pct"] = 2
            structure["companies"][code]["phase_evidence"].update(
                return_3d_pct=-1 if i <= 14 else None,
                return_5d_pct=3 if i == 13 else None,
                volume_ratio_1d=2.5)
        for _ in range(2):
            result = build(latest, index, structure, catalog)
            theme, = result["research_candidates"]
            lead, = result["crosscheck_shortlist"]
            for row in (theme, lead):
                self.assertEqual(row["usable_stock_count"], 12)
                self.assertEqual(row["median_return_1d_pct"], 3)
                self.assertEqual(row["median_return_3d_pct"], 6)
                self.assertIsNone(row["median_return_5d_pct"])
                self.assertEqual(row["median_volume_ratio_vs_20d"], 2)
            self.assertEqual(theme["breadth_3d"], .75)
            self.assertIsNone(theme["breadth_5d"])
            children = {r["industry_code"]: r for r in lead["industry_evidence"]}
            self.assertEqual(children["S100101"]["median_return_5d_pct"], 4)
            self.assertIsNone(children["S300101"]["median_return_3d_pct"])
            industries.reverse()

    def test_strong_sw3_inside_weak_sw2_gets_separate_review_hint(self):
        # Like 2026-11-12 offline pharmacies: weak SW2 aggregation must not
        # swallow the stronger SW3; neither the group rank nor slots change.
        data = list(sample_data())
        for item in data[1]["companies"].values():
            if item["industry_code"] == "S200101":
                item["industry_code"] = "S100102"
        data[3] = copy.deepcopy(data[3])
        for theme in data[3]["themes"]:
            for item in theme["industries"]:
                if item["code"] == "S200101":
                    item["code"] = "S100102"
        data[3]["base_industry_groups"] = [
            {"group_id": "sw_l2_1001", "group_name": "Weak broad sector",
             "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": "100100",
             "industry_count": 2, "industries": [
                 {"code": "S100101", "name": "Test core industry", "role": "core"},
                 {"code": "S100102", "name": "Related only", "role": "core"}]},
            {"group_id": "sw_l2_3001", "group_name": "Other broad sector",
             "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": "300100",
             "industry_count": 1, "industries": [
                 {"code": "S300101", "name": "Unmapped hot", "role": "core"}]},
        ]
        # Complete auxiliary scan can identify a child even when it was
        # capacity-deferred by the earlier three-seed shortlist.
        data[4] = copy.deepcopy(data[4])
        # Isolate one divergent signal; the other synthetic audit row has
        # an intentionally exaggerated relative score not backed by quotes.
        data[4]["sectors"][0]["channels"] = []
        data[4]["sectors"][1]["reason"] = "CAPACITY_DEFERRED"
        data[4]["sectors"][1]["median_3d_pct"] = -.215
        data[4]["sectors"][1]["median_5d_pct"] = -2.975
        result = build(*data)
        hints = result["sw3_independent_review_hints"]
        self.assertEqual([h["industry_code"] for h in hints], ["S100101"])
        hint = hints[0]
        self.assertEqual(hint["parent_group_name"], "Weak broad sector")
        self.assertEqual(hint["parent_channels"], [])
        self.assertIn("STRONG", hint["channels"])
        self.assertEqual(hint["sector_audit_reason"], "CAPACITY_DEFERRED")
        self.assertLess(hint["median_return_3d_pct"], 0)
        self.assertFalse(hint["automatic_trend_admission"])
        self.assertEqual(result["scan_summary"]["sw3_independent_review_hint_count"], 1)
        self.assertNotIn("industry:S100101",
                         [x["source_id"] for x in result["crosscheck_shortlist"]])
        self.assertLessEqual(len(result["crosscheck_shortlist"]), 10)
        self.assertNotIn("market_state", hint)
        self.assertNotIn("d123_stage", hint)

    def single_industry_parents(self):
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["base_industry_groups"] = [
            {"group_id": "sw_l2_1001", "group_name": "Strong broad sector",
             "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": "100100",
             "industry_count": 1, "industries": [
                 {"code": "S100101", "name": "Test core industry", "role": "core"}]},
            {"group_id": "sw_l2_2001", "group_name": "Weak broad sector",
             "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": "200100",
             "industry_count": 1, "industries": [
                 {"code": "S200101", "name": "Related only", "role": "core"}]},
            {"group_id": "sw_l2_3001", "group_name": "Strong other sector",
             "group_kind": "SW_L2_TAXONOMY", "sw_level2_code": "300100",
             "industry_count": 1, "industries": [
                 {"code": "S300101", "name": "Unmapped hot", "role": "core"}]},
        ]
        data[4] = copy.deepcopy(data[4])
        data[4]["sectors"][0]["channels"] = []
        return data

    def test_two_strong_members_do_not_create_an_industry_hint(self):
        latest, index, structure, catalog, _ = self.single_industry_parents()
        leaders = {"000007", "000008"}
        history = {}
        for code, quote in latest["stocks"].items():
            if code in leaders:
                quote["change_pct"] = 7
            prev = 105 if code in leaders else 100
            close = prev * (1 + quote["change_pct"] / 100)
            history[code] = [
                {"date": day, "close": price, "high": price + 1, "low": price - 1}
                for day, price in [("2026-10-07", 100), ("2026-10-08", prev),
                                   (latest["trade_date"], close)]]

        _, audit, members = build_sectors(latest, index, structure, daily_history=history)
        for code in leaders:
            prior, today = members["industries"]["industry:S200101"][code][-2:]
            self.assertGreater(prior.close, prior.prior_high)
            self.assertGreater(today.close, prior.prior_high)
            self.assertGreater(min(prior.excess_vs_market_pct, today.excess_vs_market_pct), 0)
        result = build(latest, index, structure, catalog, audit)
        self.assertEqual(result["sw3_independent_review_hints"], [])
        self.assertFalse(any("S200101" in item["industry_codes"]
                             for item in result["crosscheck_shortlist"]))

    def test_sw3_review_hint_does_not_duplicate_strong_parent(self):
        data = self.single_industry_parents()
        result = build(*data)
        self.assertEqual(result["sw3_independent_review_hints"], [])
        self.assertEqual(result["scan_summary"]["sw3_independent_review_hint_count"], 0)

    def test_assisted_discovery_requires_same_independent_evidence_review(self):
        protocol = (Path(__file__).resolve().parents[1] /
                    "skill/TREND_REGISTRY_PROTOCOL.md").read_text(encoding="utf-8")
        self.assertIn("sw3_independent_review_hints", protocol)
        self.assertIn("辅助线索与独立发现采用同一研究标准", protocol)
        self.assertIn("candidate_disposition_audit", protocol)
        self.assertIn("不得因其来自辅助发现", protocol)

    def test_crosscheck_unifies_industry_and_theme_without_duplicate_slots(self):
        result = build(*sample_data())
        leads = result["crosscheck_shortlist"]
        self.assertEqual(len(leads), 2)
        self.assertEqual([lead["rank"] for lead in leads], [1, 2])
        self.assertIn("industry:S300101", [lead["source_id"] for lead in leads])
        # The curated theme and its single core industry share six stocks:
        # whichever ranks first may enter, but they cannot take two slots.
        overlap = {"industry:S100101", "RESEARCH_THEME:test"}
        self.assertEqual(len(overlap & {lead["source_id"] for lead in leads}), 1)
        self.assertTrue(all(lead["usable_stock_count"] >= 3 for lead in leads))
        self.assertEqual(result["scan_summary"]["crosscheck_shortlist_count"], 2)

    def test_crosscheck_caps_themes_at_ten_and_is_deterministic(self):
        latest, index, structure, catalog, audit = sample_data()
        for group in range(4):
            industry_code = f"S{group + 4}00101"
            for i in range(5):
                stock = f"{100 + group * 5 + i:06d}"
                latest["stocks"][stock] = {"change_pct": 5, "confidence": "high"}
                index["companies"][stock] = {
                    "mapping_status": "mapped", "industry_code": industry_code,
                    "sw_level3_name": f"Additional hot {group}"}
                structure["companies"][stock] = {
                    "data_status": "verified", "data_date": latest["trade_date"],
                    "phase_evidence": {"return_3d_pct": 6, "return_5d_pct": 3,
                                       "volume_ratio_1d": 1.5}}
            audit["sectors"].append({
                "kind": "industry", "id": "industry:" + industry_code,
                "name": f"Additional hot {group}", "channels": ["STRONG"],
                "score": 8, "sample_quality": "OK",
                "member_count": 5, "usable_count": 5, "median_1d_pct": 5,
                "advance_ratio": 1,
                "relative_1d_vs_market_median_pct": 5,
                "acceleration_3d_vs_5d": 4})
        audit["industry_count"] = 7
        first = build(latest, index, structure, catalog, audit)
        second = build(latest, index, structure, catalog, audit)
        self.assertEqual(len(first["crosscheck_shortlist"]), 6)
        self.assertEqual(first["crosscheck_shortlist"], second["crosscheck_shortlist"])
        self.assertEqual(len({lead["source_id"] for lead in first["crosscheck_shortlist"]}), 6)

    def test_small_sample_industry_can_enter_crosscheck_but_is_discounted(self):
        latest, index, structure, catalog, audit = sample_data()
        for code in ("000017", "000018"):
            del index["companies"][code]
        row = audit["sectors"][0]
        row["member_count"] = 4
        row["usable_count"] = 4
        row["sample_quality"] = "SMALL_SAMPLE"
        result = build(latest, index, structure, catalog, audit)
        lead = next(x for x in result["crosscheck_shortlist"]
                    if x["source_id"] == "industry:S300101")
        self.assertEqual(lead["sample_quality"], "SMALL_SAMPLE")
        self.assertLess(lead["review_priority_score"], lead["score"])

    def test_compact_shortlist_core_only_and_research_only_roles(self):
        result = build(*sample_data())
        self.assertEqual(result["scan_summary"]["themes_evaluated"], 2)
        self.assertEqual(len(result["research_candidates"]), 1)
        candidate = result["research_candidates"][0]
        self.assertEqual(candidate["theme_id"], "test")
        self.assertEqual(candidate["core_stock_count"], 6)
        self.assertEqual(candidate["usable_stock_count"], 6)
        self.assertEqual(candidate["breadth_1d"], 1)
        self.assertEqual(candidate["median_return_1d_pct"], 4)
        self.assertEqual(candidate["related_industry_codes_not_scored"], ["S200101"])
        self.assertNotIn("core_industries", candidate)
        self.assertTrue(result["no_trade_signal"])
        self.assertTrue(result["auxiliary_only"])
        self.assertEqual(result["decision_authority"], "independent_model_research_only")
        self.assertNotIn("trend_state", candidate)
        self.assertNotIn("priority_rank", candidate)
        self.assertEqual(len(result["unmapped_industry_alerts"]), 1)
        self.assertEqual(result["unmapped_industry_alerts"][0]["industry_code"], "S300101")

    def test_independent_research_snapshot_has_no_prior_theme_bias(self):
        result = build(*sample_data())
        self.assertNotIn("tracked_theme_alerts", result)
        self.assertNotIn("unknown_tracked_themes", result["scan_summary"])
        self.assertNotIn("registry_baseline_trade_date", result["scan_summary"])
        self.assertEqual(result["decision_authority"], "independent_model_research_only")
        self.assertNotIn("legacy", str(result).lower())

    def test_not_all_themes_are_written_to_snapshot(self):
        result = build(*sample_data(), max_research=1)
        self.assertEqual(len(result["research_candidates"]), 1)
        self.assertNotIn("full_theme_metrics", result)
        self.assertEqual(result["scan_summary"]["all_theme_detail_retention"],
                         "computed_in_memory_not_persisted")

    def test_low_sample_theme_does_not_become_candidate(self):
        data = list(sample_data())
        for code in list(data[1]["companies"]):
            if data[1]["companies"][code]["industry_code"] == "S100101" and int(code) > 4:
                data[1]["companies"].pop(code)
        # Keep the sector audit aligned with the modified test industry index.
        data[4] = copy.deepcopy(data[4])
        core = next(x for x in data[4]["sectors"]
                    if x["id"] == "industry:S100101")
        core["member_count"] = 4
        core["sample_quality"] = "SMALL_SAMPLE"
        result = build(*data)
        self.assertEqual(len(result["research_candidates"]), 0)
        self.assertEqual(result["scan_summary"]["invalid_or_low_sample_themes"], 1)

    def test_catalog_asof_future_and_retrospective_label(self):
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["catalog_as_of_date"] = "2026-10-11"
        with self.assertRaisesRegex(ValueError, "point_in_time_violation"):
            build(*data)
        retrospective = build(*data, retrospective=True)
        self.assertEqual(retrospective["status"], "RETROSPECTIVE_MAPPING_SMOKE")
        self.assertFalse(retrospective["point_in_time_eligible"])

    def test_strict_date_and_mapping_gates(self):
        data = list(sample_data())
        data[2] = copy.deepcopy(data[2])
        data[2]["reference_trade_date"] = "2026-10-08"
        with self.assertRaisesRegex(ValueError, "structure_date_mismatch"):
            build(*data)
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["themes"][0]["industries"][0]["name"] = "Invented"
        with self.assertRaisesRegex(ValueError, "catalog_industry_not_in_same_universe"):
            build(*data)
        data = list(sample_data())
        data[4] = copy.deepcopy(data[4])
        data[4]["trade_date"] = "2026-10-08"
        with self.assertRaisesRegex(ValueError, "sector_audit_date_or_coverage_mismatch"):
            build(*data)

    def test_catalog_does_not_become_handoff_or_apply_alias_scores(self):
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["authority"] = "PRIMARY"
        with self.assertRaisesRegex(ValueError, "catalog_cannot_be_authoritative"):
            build(*data)
        data = list(sample_data())
        data[3] = copy.deepcopy(data[3])
        data[3]["themes"][0]["industries"].append(
            {"code": "S100101", "name": "Test core industry", "role": "core"})
        with self.assertRaisesRegex(ValueError, "catalog_invalid_industry_code"):
            build(*data)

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
        report = build(latest, index, structure, catalog, audit)
        self.assertEqual(report["scan_summary"]["taxonomy_covered_level3_industries"], 3)
        self.assertEqual(report["scan_summary"]["themes_evaluated"], 1)
        self.assertEqual(catalog, original)

    def test_taxonomy_groups_are_an_independent_market_evidence_layer(self):
        data = list(sample_data())
        # Make both strong independent groups beat a low overall market median.
        for i in range(19, 26):
            code = f"{i:06d}"
            data[0]["stocks"][code] = {"change_pct": -3, "confidence": "high"}
            data[1]["companies"][code] = {
                "mapping_status": "mapped", "industry_code": "S200101",
                "sw_level3_name": "Related only"}
            data[2]["companies"][code] = {
                "data_status": "verified", "data_date": data[0]["trade_date"],
                "phase_evidence": {"return_3d_pct": -4, "return_5d_pct": -2,
                                   "volume_ratio_1d": 1.5}}
        data[3] = copy.deepcopy(data[3])
        data[3]["base_industry_groups"] = [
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
        result = build(*data, max_research=3)
        self.assertEqual(result["scan_summary"]["taxonomy_groups_evaluated"], 3)
        self.assertEqual(result["scan_summary"]["taxonomy_covered_level3_industries"], 3)
        self.assertEqual(result["scan_summary"]["themes_evaluated"], 2)
        self.assertEqual(result["scan_summary"]["curated_candidates_returned"], 1)
        self.assertEqual(result["scan_summary"]["taxonomy_candidates_returned"], 1)
        self.assertEqual(len(result["research_candidates"]), 2)
        self.assertEqual({x["evidence_group_type"] for x in result["research_candidates"]},
                         {"RESEARCH_THEME", "SW_L2_TAXONOMY"})
        self.assertEqual(result["unmapped_industry_alerts"][0]["industry_code"], "S300101")
        self.assertTrue(result["auxiliary_only"])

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
            build(*data)
        data[3]["base_industry_groups"] = copy.deepcopy(baseline)
        data[3]["base_industry_groups"][1]["group_id"] = "sw_l2_1001"
        with self.assertRaisesRegex(ValueError, "taxonomy_invalid_group_identity"):
            build(*data)
        data[3]["base_industry_groups"] = copy.deepcopy(baseline)
        data[3]["base_industry_groups"][2]["sw_level2_code"] = "100100"
        with self.assertRaisesRegex(ValueError, "taxonomy_code_hierarchy_mismatch"):
            build(*data)

    def test_broad_resonance_beats_single_small_spike(self):
        groups, features = {}, {}
        cases = [("S100101", 5, 5.4, 1, 2, 1),
                 ("S200101", 8, 3.5, 1.8, -4, -7),
                 ("S200102", 8, 3.4, 1.8, -4, -7),
                 ("S200103", 8, 3.3, 1.8, -4, -7),
                 ("S200104", 8, 3.2, 1.8, -4, -7)]
        for sector, n, change, volume, three, five in cases:
            groups[sector] = set()
            for i in range(n):
                symbol = sector + "_" + str(i)
                groups[sector].add(symbol)
                features[symbol] = {"r1": change, "r3": three, "r5": five,
                                    "volume": volume}
        themes = []
        for key, codes in [("Small spike", ["S100101"]),
                           ("Broad participation", [x[0] for x in cases[1:]])]:
            t = _theme_metrics(
                {"theme_id": key, "theme_name": key,
                 "industries": [{"code": code, "role": "core"} for code in codes]},
                groups, features, .5)
            t["evidence_group_type"] = "SW_L2_TAXONOMY"
            themes.append(t)
        result = _crosscheck_shortlist(None, groups, [], themes, features, .5, .5)
        self.assertEqual(result[0]["name"], "Broad participation")
        self.assertEqual(result[0]["industry_count"], 4)
        self.assertEqual(result[0]["advancing_count"], 32)
        self.assertLess(result[0]["median_return_3d_pct"], 0)
        self.assertEqual(result[0]["component_weights"], {
            "relative_strength": 30, "breadth": 20,
            "industry_resonance": 25, "volume_participation": 15,
            "recent_structure": 10})
        self.assertEqual(result[0]["volume_evidence_basis"], "PRICE_VOLUME_PROXY")

    def test_negative_three_five_day_does_not_prevent_new_surge(self):
        groups, features = {}, {}
        for sector in ("S100101", "S100102"):
            groups[sector] = set()
            for i in range(6):
                stock = sector + "-" + str(i)
                groups[sector].add(stock)
                features[stock] = {"r1": 3, "r3": -5, "r5": -10, "volume": 1.5}
        t = _theme_metrics(
            {"theme_id": "new", "theme_name": "New surge",
             "industries": [{"code": code, "role": "core"} for code in groups]},
            groups, features, .3)
        t["evidence_group_type"] = "SW_L2_TAXONOMY"
        result = _crosscheck_shortlist(None, groups, [], [t], features, .3, .5)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["strong_industry_count"], 2)
        self.assertEqual(result[0]["median_return_5d_pct"], -10)

    def test_single_composite_shortlist_has_auditable_components(self):
        result = build(*sample_data())
        self.assertEqual(result["scan_summary"]["crosscheck_scoring"],
                         "SW2_AND_VERIFIED_THEME_COMPOSITE_30_20_25_15_10")
        self.assertLessEqual(len(result["crosscheck_shortlist"]), 10)
        self.assertTrue(all(sum(x["component_weights"].values()) == 100
                            and len(x["component_scores"]) == 5
                            for x in result["crosscheck_shortlist"]))


    def test_ten_theme_slots_keep_level3_identity_and_reserve_sustained_breadth(self):
        groups, features = {}, {}
        def add_industry(code, count, change, r3, r5, volume):
            groups[code] = set()
            for i in range(count):
                stock = code + "-" + str(i)
                groups[code].add(stock)
                features[stock] = {"r1": change, "r3": r3, "r5": r5,
                                   "volume": volume}

        # Several disconnected one-day spikes should not crowd out a
        # slower multi-L3 photovoltaic structure, even when all are positive.
        for i in range(12):
            # Outrank the 29-member pooled theme on breadth as well as daily strength.
            add_industry(f"S70{i:04d}", 30, 9, -5, -8, 2.0)
        photovoltaic_codes = ["S630501", "S630502", "S630503", "S630504", "S630505"]
        for code, count, change, r3, r5 in [
            ("S630501", 6, 2.5, 4, -1),
            ("S630502", 8, 3.0, 7, 4),
            ("S630503", 2, 5, 6, 2),
            ("S630504", 11, 2.8, 6, .3),
            ("S630505", 2, 4, 6, 1),
        ]:
            add_industry(code, count, change, r3, r5, 1.5)
        taxonomy = []
        for i in range(12):
            code = f"S70{i:04d}"
            t = _theme_metrics(
                {"theme_id": code, "theme_name": "Spike " + str(i),
                 "industries": [{"code": code, "name": "Spike " + str(i),
                                 "role": "core"}]}, groups, features, .5)
            t["evidence_group_type"] = "SW_L2_TAXONOMY"
            taxonomy.append(t)
        pv = _theme_metrics(
            {"theme_id": "sw_l2_6305", "theme_name": "光伏设备",
             "industries": [
                 {"code": code, "name": "Photovoltaic " + str(i), "role": "core"}
                 for i, code in enumerate(photovoltaic_codes)]},
            groups, features, .5)
        pv["evidence_group_type"] = "SW_L2_TAXONOMY"
        taxonomy.append(pv)
        result = _crosscheck_shortlist(None, groups, [], taxonomy,
                                       features, .5, .5)
        self.assertEqual(len(result), 10)
        self.assertEqual(len({x["source_id"] for x in result}), 10)
        chosen = next(x for x in result if x["name"] == "光伏设备")
        self.assertEqual(chosen["selection_track"], "MULTI_L3_PERSISTENCE")
        self.assertEqual(chosen["persistent_industry_count"], 2)
        self.assertEqual(chosen["industry_codes"], photovoltaic_codes)
        self.assertEqual([x["industry_code"] for x in chosen["industry_evidence"]],
                         photovoltaic_codes)
        self.assertEqual(chosen["industry_evidence"][2]["usable_count"], 2)
        self.assertFalse(chosen["industry_evidence"][2]["persistent_structure_hint"])
        self.assertNotIn("market_state", chosen)
        self.assertNotIn("in_new_position_priority", chosen)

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
