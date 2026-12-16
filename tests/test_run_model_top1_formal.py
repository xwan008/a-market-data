import copy
import json
import unittest
from unittest.mock import patch
import test_research_model_top1 as fixture
from scripts import run_model_top1_formal as formal, trend_buy_handoff as handoff

class FormalTop1Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ModelTop1Test()
        self.f.setUp()
        f=self.f
        dates=["2026-11-18","2026-11-19","2026-11-20","2026-11-23",f.day]
        stamp=f.day+"T19:00:00+08:00"
        industry=f.pick["industry_code"]
        stocks={}
        for code in f.codes:
            rows=[{"date":d,"main_net_cny":1,"amount_cny":100} for d in dates]
            stocks[code]={"code":code,"provider":"tencent","trade_date":f.day,"queried_at":stamp,
                          "sources":["https://example.com/synthetic"],"daily":rows,"windows":formal.funds.metrics(rows)}
            f.pick["research_matrix"][code]["A"]["frozen_fund_ref"]="fund_flow.groups/"+industry+"/stocks/"+code
        f.admission["fund_flow"]={"trade_date":f.day,"collected_at":stamp,"groups":[{
            "industry_code":industry,"candidate_codes":f.codes,"status":"VERIFIED","provider":"tencent",
            "definition":formal.funds.DEFINITIONS["tencent"],"stocks":stocks,
            "attempts":[{"provider":"tencent","queried_at":stamp,"errors":{}}]}]}
        f.raw=json.dumps(f.admission).encode()
        f.selections["source_blob"]=formal.model.git_blob_sha(f.raw)
        for c in f.research["companies"]:
            c.update(trend_name="银行",industry_name="国有大型银行Ⅲ",company_name=c["code"])
        self.evidence={"as_of_date":f.day,"explicit_no_prior_formal_or_archive_input":True,
                       "reviews":[{"code":c,"review_evidence_date":f.day,
                                   "transmission":"SUPPORTED","source_review":"synthetic",
                                   "review_basis":"synthetic"} for c in f.codes],
                       "top1_selection":f.selections}
    def run_formal(self):
        f=self.f
        return formal.generate(f.raw,f.research,f.structure,self.evidence,"synthetic-run")

    def test_shared_source_references_preserve_formal_result_and_report(self):
        from scripts import trend_buy_token_views as views
        f = self.f
        for row in self.evidence["reviews"]:
            code = row["code"]
            row["source_materials"] = [
                {"category": category, "title": "synthetic", "url": "https://example.com/" + code + "/" + category,
                 "published_at": f.day, "asof": f.day}
                for category in "ABCDE"
            ]
            for material in row["source_materials"]:
                f.pick["research_matrix"][code][material["category"]]["sources"] = [material["url"]]
        original = copy.deepcopy(self.evidence)
        expected = self.run_formal()
        for row in self.evidence["reviews"]:
            for index, material in enumerate(row["source_materials"]):
                f.pick["research_matrix"][row["code"]][material["category"]]["sources"] = [index]
        compact_input = copy.deepcopy(self.evidence)
        self.assertEqual(formal.model.expand_evidence_sources(compact_input), original)
        self.assertEqual(self.run_formal(), expected)
        self.assertEqual(self.evidence, compact_input)

        upstream = json.dumps({"trade_date": f.day, "signals": [
            {"trend_name": "银行", "industry_codes": [f.pick["industry_code"]]}]}).encode()
        index = json.dumps({"trade_date": f.day}).encode()
        def report(evidence):
            raw = json.dumps(evidence).encode()
            result = copy.deepcopy(expected)
            result["fresh_mainline_provenance"] = {
                "company_research_admission_sha": views.blob(f.raw),
                "company_review_sha": views.blob(raw),
                "industry_handoff_sha": views.blob(upstream),
                "frozen_company_index_sha": views.blob(index),
                "source_trade_date": f.day,
                "old_formal_or_replay_used_as_input": False,
                "github_actions_run_id": "synthetic-run",
            }
            formal_raw = json.dumps(result).encode()
            handoff_raw = json.dumps(handoff.project(result, views.blob(formal_raw))).encode()
            return views.publication_view(formal_raw, handoff_raw, f.raw, raw,
                                          upstream_raw=upstream, index_raw=index)
        before, after = report(original), report(compact_input)
        self.assertEqual(before["groups"], after["groups"])
        self.assertEqual(before["monitoring_codes"], after["monitoring_codes"])
        # An explicit source not shared by the review still retains its URL.
        cell = f.pick["research_matrix"][f.codes[0]]["B"]
        cell["sources"] = [1, "https://example.com/additional"]
        expanded = formal.model.expand_evidence_sources(self.evidence)
        self.assertEqual(expanded["top1_selection"]["items"][0]["research_matrix"][f.codes[0]]["B"]["sources"],
                         [original["reviews"][0]["source_materials"][1]["url"], "https://example.com/additional"])
        for invalid in (-1, 5, True, 0, None):
            cell["sources"] = [invalid]
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                formal.model.expand_evidence_sources(self.evidence)

    def test_missing_fund_refs_are_normalized_without_research_changes(self):
        f = self.f
        for code in f.codes:
            f.pick["research_matrix"][code]["A"]["sources"] = ["https://example.com/synthetic"]
        expected = self.run_formal()
        for code in f.codes:
            del f.pick["research_matrix"][code]["A"]["frozen_fund_ref"]
        raw_evidence = copy.deepcopy(self.evidence)
        self.assertEqual(self.run_formal(), expected)
        self.assertEqual(self.evidence, raw_evidence)

    def test_omitted_reference_does_not_bypass_evidence_gates(self):
        f = self.f
        code = f.codes[0]
        cell = f.pick["research_matrix"][code]["A"]
        cell["sources"] = ["https://example.com/synthetic"]
        del cell["frozen_fund_ref"]
        base = copy.deepcopy(self.evidence)
        def rejected(evidence, pattern):
            with patch.object(formal.model, "price_only_decision") as evaluate:
                with self.assertRaisesRegex(ValueError, pattern):
                    formal.generate(f.raw,f.research,f.structure,evidence,"synthetic-run")
                evaluate.assert_not_called()
        for change, pattern in (
            ({"status":"UNKNOWN"}, "RESEARCH_CATEGORY_NOT_VERIFIED"),
            ({"sources":[]}, "RESEARCH_CATEGORY_NOT_VERIFIED"),
            ({"sources":["https://example.com/unrelated"]}, "MODEL_FROZEN_FUND_SOURCE_REQUIRED"),
            ({"frozen_fund_ref":"fund_flow.groups/wrong/stocks/"+code}, "MODEL_FROZEN_FUND_REFERENCE_REQUIRED"),
            ({"frozen_fund_ref":None}, "MODEL_FROZEN_FUND_REFERENCE_REQUIRED"),
        ):
            bad = copy.deepcopy(base)
            bad["top1_selection"]["items"][0]["research_matrix"][code]["A"].update(change)
            rejected(bad, pattern)
        bad = copy.deepcopy(base)
        bad["top1_selection"]["source_blob"] = "0"*40
        rejected(bad, "ADMISSION_BLOB_MISMATCH")
        bad = copy.deepcopy(base)
        bad["top1_selection"]["items"][0]["candidate_codes"].reverse()
        rejected(bad, "FROZEN_ROSTER_OR_ORDER_MISMATCH")
        del f.admission["fund_flow"]
        f.raw = json.dumps(f.admission).encode()
        base["top1_selection"]["source_blob"] = formal.model.git_blob_sha(f.raw)
        rejected(base, "FUND_SNAPSHOT_REQUIRED")

    def test_price_only_top1_and_roster_retained(self):
        self.f.structure["prediction_inputs"]={"601328":{"code":"601328","as_of_date":self.f.day,"close":9,"atr":.3,"features":[0]*14,"market_source_blob":"a"*40,"history_source_blob":"b"*40}}
        with patch.object(formal.model,"price_only_decision",wraps=formal.model.price_only_decision) as evaluate:
            result=self.run_formal()
        evaluate.assert_called_once()
        self.assertEqual(evaluate.call_args.args[0]["code"],"601328")
        self.assertEqual(result["python_top5_by_industry"][0]["selected_codes"],self.f.codes)
        self.assertEqual(result["selection_policy"],formal.POLICY)
        self.assertLessEqual(set(result),handoff.FORMAL_RESULT_FIELDS)
        self.assertNotIn("focus_watchlist",result)
        self.assertEqual(result["top1_by_industry"][0]["items"][0]["code"],"601328")
        self.assertEqual(len(result["company_reviews"]),5)
        self.assertTrue(result["production_eligible"])
        self.assertEqual(result["coverage"]["selected"],5)
        self.assertEqual(result["coverage"]["judged"],1)
        self.assertEqual(result["summary"]["eligible"],1)
        h=handoff.project(result,"synthetic-sha")
        self.assertEqual([x["code"] for x in h["items"]],["601328"])
        self.assertEqual(h["selection_policy"],formal.POLICY)
        self.assertEqual(h["schema_version"],"trend_buy_handoff_v3")
        self.assertEqual(h["items"][0]["prediction"]["prediction_status"],"AVAILABLE")
        self.assertNotIn("entry_zone",h["items"][0])
        self.assertNotIn("status",h["items"][0])

    def test_read_only_metadata_and_wrong_priority_scope_cannot_be_published(self):
        result = self.run_formal()
        archived = {**result, "focus_watchlist": []}
        self.assertEqual(handoff.project(archived, "blob"), handoff.project(result, "blob"))
        with self.assertRaisesRegex(ValueError, "unexpected_formal_result_fields"):
            handoff.project(archived, "blob", for_publication=True)
        with self.assertRaisesRegex(ValueError, "PRIORITY_SCOPE_MISMATCH"):
            handoff.project({**result, "cross_industry_priority": {}}, "blob", for_publication=True)

    def test_empty_peer_group_does_not_block_other_groups(self):
        f=self.f
        sector="S421001"
        f.admission["industries"].append({"industry_code":sector,"trend_name":"航空运输",
            "selected_codes":[],"admission_status":"NO_CANDIDATES",
            "reason":"INSUFFICIENT_QUALIFIED_PEERS","comparable_peer_count":2})
        f.admission["fund_flow"]["groups"].append({"industry_code":sector,"candidate_codes":[],
            "status":"SKIPPED_NO_CANDIDATES","provider":None,"stocks":{},"attempts":[]})
        empty={"industry_code":sector,"candidate_codes":[],"status":"NO_SELECTION",
            "top1_code":None,"reason":"INSUFFICIENT_QUALIFIED_PEERS"}
        f.selections["items"].append(empty)
        def bind():
            f.raw=json.dumps(f.admission).encode()
            f.selections["source_blob"]=formal.model.git_blob_sha(f.raw)
        bind()
        result=self.run_formal()
        self.assertEqual(result["top1_decisions"][1]["selection_status"],"NO_SELECTION")
        self.assertEqual(result["top1_by_industry"][1]["items"],[])
        self.assertEqual(len(handoff.project(result,"synthetic-sha")["items"]),1)
        empty["status"]="INCOMPLETE"
        with self.assertRaisesRegex(ValueError,"EMPTY_ROSTER_MUST_ABSTAIN"):
            self.run_formal()
        empty["status"]="NO_SELECTION"
        f.admission["industries"]=f.admission["industries"][1:]
        f.admission["selected_company_count"]=0
        f.admission["fund_flow"]["groups"]=f.admission["fund_flow"]["groups"][1:]
        f.selections["items"]=[empty]
        f.research["companies"]=[]
        f.research["selected_company_count"]=0
        self.evidence["reviews"]=[]
        bind()
        with patch.object(formal.model,"price_only_decision") as evaluate:
            result=self.run_formal()
        evaluate.assert_not_called()
        self.assertEqual(handoff.project(result,"synthetic-sha")["items"],[])

    def test_fund_missing_blocks_complete_before_risk(self):
        del self.f.admission["fund_flow"]
        self.f.raw=json.dumps(self.f.admission).encode()
        self.f.selections["source_blob"]=formal.model.git_blob_sha(self.f.raw)
        with patch.object(formal.model,"price_only_decision") as evaluate:
            with self.assertRaisesRegex(ValueError,"FUND_SNAPSHOT_REQUIRED"):
                self.run_formal()
            evaluate.assert_not_called()

    def test_abstention_empty_handoff(self):
        self.f.pick.update(status="INCOMPLETE",top1_code=None)
        with patch.object(formal.model,"price_only_decision") as evaluate:
            result=self.run_formal()
        evaluate.assert_not_called()
        self.assertEqual(result["coverage"]["judged"],0)
        self.assertEqual(handoff.project(result,"synthetic-sha")["items"],[])

    def test_hard_eligibility_retained(self):
        company=next(c for c in self.f.research["companies"] if c["code"]=="601328")
        for key,value,status in (("transmission","NOT_SUPPORTED","excluded"),("material_risk_unresolved",True,"unverified")):
            with self.subTest(status=status):
                original=copy.deepcopy(company)
                company[key]=value
                result=self.run_formal()
                self.assertEqual(handoff.project(result,"synthetic-sha")["items"],[])
                self.assertEqual(result["summary"][status],1)
                company.clear()
                company.update(original)

    def test_missing_prediction_does_not_block_monitoring(self):
        result=self.run_formal()
        item=handoff.project(result,"synthetic-sha")["items"][0]
        self.assertEqual(item["code"],"601328")
        self.assertEqual(item["prediction"]["prediction_status"],"UNAVAILABLE")
        self.assertIsNone(item["prediction"]["prediction_zone"])

    def test_reject_inconsistent_top1_handoff(self):
        result=self.run_formal()
        result["top1_decisions"][0]["top1_code"]="601288"
        with self.assertRaises(ValueError):
            handoff.project(result,"synthetic-sha")
        self.evidence.pop("top1_selection")
        with self.assertRaises(KeyError):
            self.run_formal()

    def test_noncanonical_policy_blocked_for_all_publication_dates(self):
        result=self.run_formal()
        result.pop("selection_policy")
        for day in ("2026-10-09", "2026-11-25", "2026-12-01"):
            with self.subTest(day=day):
                result["trade_date"]=day
                with self.assertRaisesRegex(ValueError,"invalid_selection_policy"):
                    handoff.project(result,"synthetic-sha")

    def test_producer_rejects_invalid_prediction_and_identity(self):
        self.f.structure["prediction_inputs"]={"601328":{"code":"601328","as_of_date":self.f.day,"close":9,"atr":.3,"features":[0]*14,"market_source_blob":"a"*40,"history_source_blob":"b"*40}}
        result=self.run_formal()
        published=handoff.project(result,"synthetic-sha")
        mutations=[
            lambda x:x.update(rank=2),
            lambda x:x.update(market_state="候选趋势"),
            lambda x:x.update(code="invalid"),
            lambda x:x.update(entry_zone=[9,10]),
            lambda x:x["prediction"].update(prediction_zone=[8,9]),
            lambda x:x["prediction"].update(model_source_blob="bad"),
            lambda x:x["prediction"].update(not_buy_order=False),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                tampered=copy.deepcopy(published)
                mutate(tampered["items"][0])
                with self.assertRaises(ValueError):
                    handoff.validate_items(tampered)

    def test_unexpected_formal_result_field_rejected(self):
        result=self.run_formal()
        result["unexpected_field"]=[]
        with self.assertRaisesRegex(ValueError,"unexpected_formal_result_fields"):
            handoff.project(result,"synthetic-sha")

    def test_old_or_future_reviews_rejected(self):
        self.evidence["reviews"][0]["review_evidence_date"]="2026-11-23"
        with self.assertRaises(ValueError):
            self.run_formal()
        self.evidence["reviews"][0]["review_evidence_date"]=self.f.day
        self.evidence["reviews"][0]["source_materials"]=[{
            "asof":self.f.day,"published_at":"2026-11-25","url":"https://example.com"}]
        with self.assertRaises(ValueError):
            self.run_formal()


    def test_review_source_preflight_and_final_share_same_contract(self):
        f = self.f
        valid = {"category":"B", "asof":f.day, "published_at":f.day,
                 "url":"https://example.com/synthetic"}
        row = self.evidence["reviews"][0]
        row["source_materials"] = [valid.copy()]
        code = row["code"]
        self.assertEqual(formal.validate_review_records(
            self.evidence, f.day, f.codes), self.evidence["reviews"])
        self.run_formal()
        for fields, reason in (
            ({"published_at":None}, "published_at_missing"),
            ({"published_at":""}, "published_at_missing"),
            ({"published_at":"2026-12-31"}, "published_at_future"),
            ({"asof":"2026-01-01"}, "asof_mismatch"),
            ({"url":"http://example.com"}, "url_not_https"),
        ):
            with self.subTest(reason=reason):
                row["source_materials"] = [{**valid, **fields}]
                pattern = "INVALID_REVIEW_SOURCE:" + code + ":B:0:" + reason
                with self.assertRaisesRegex(ValueError, pattern):
                    formal.validate_review_records(self.evidence, f.day, f.codes)
                with patch.object(formal.model, "price_only_decision") as evaluate:
                    with self.assertRaisesRegex(ValueError, pattern):
                        self.run_formal()
                    evaluate.assert_not_called()
        row["source_materials"] = [valid.copy()]
        del row["source_materials"][0]["published_at"]
        with self.assertRaisesRegex(ValueError, "published_at_missing"):
            formal.validate_review_records(self.evidence, f.day, f.codes)

    def test_query_only_log_is_not_a_dated_source_material(self):
        f = self.f
        row = self.evidence["reviews"][0]
        row["source_materials"] = [{"category":"B", "asof":f.day,
                                    "published_at":f.day,
                                    "url":"https://example.com/announcement"}]
        self.f.pick["research_matrix"][row["code"]]["B"]["search_log"] = {
            "urls":["https://example.com/directory"],
            "window_end":f.day}
        before = copy.deepcopy(self.evidence)
        formal.validate_review_records(self.evidence, f.day, f.codes)
        self.run_formal()
        self.assertEqual(self.evidence, before)


class PricePredictionTests(unittest.TestCase):
    def test_invalid_price_and_features_are_unavailable(self):
        from scripts import trend_buy_price_prediction as prediction
        for features in (None, [], [0]*13, [0]*13+[float("nan")], [0]*13+[True]):
            result = prediction.predict("600000", "2026-12-04", 10, .3, features)
            self.assertEqual(result["prediction_status"], "UNAVAILABLE")
            self.assertIsNone(result["prediction_zone"])
        self.assertIsNone(prediction.predict("600000", "2026-12-04", 10, 0, [0]*14)["prediction_zone"])
        for code, day in (("bad", "2026-12-04"), ("600000", "2026-13-99")):
            with self.assertRaises(ValueError):
                prediction.predict(code, day, 10, .3, [0]*14)

    def test_completed_day_features_and_source_gates(self):
        from datetime import date, timedelta
        from scripts import trend_buy_price_prediction as prediction
        bars = [dict(date=(date(2026,11,1)+timedelta(days=i)).isoformat(),
                     open=10+i*.1, high=10.3+i*.1, low=9.8+i*.1,
                     close=10.1+i*.1, volume=1000) for i in range(21)]
        day, close = bars[-1]["date"], bars[-1]["close"]
        result = prediction.stock_features(bars, day, close)
        self.assertAlmostEqual(result["atr"], .5)
        self.assertEqual(len(result["features"]), 12)
        for bad in (bars[:-1], bars+[dict(bars[-1], date="2099-01-01")],
                    bars[:-1]+[dict(bars[-1], volume=0)],
                    bars[:-1]+[dict(bars[-1], low=close+1)]):
            self.assertIsNone(prediction.stock_features(bad, day, close))
        self.assertIsNone(prediction.stock_features(bars, day, close+1))
        market = dict(trade_date=day, benchmark_scope="VALID_QUOTED_MAPPED_MAIN_BOARD_STOCKS",
                      scan_scope="MAPPED_SW_LEVEL3_ONLY", industry_count=2,
                      market_median_return_1d_pct=.5,
                      sectors=[dict(id="a", median_1d_pct=-1), dict(id="b", median_1d_pct=2)])
        self.assertEqual(prediction.market_features(market, day), [.5, 1.5])
        self.assertIsNone(prediction.market_features(market, "2099-01-01"))
        self.assertIsNone(prediction.market_features(dict(market, industry_count=3), day))


class PriorityTests(unittest.TestCase):
    def setUp(self):
        from trend_buy_priority_fixture import add_priority
        self.eligible = [{"code": c} for c in ("000001", "000002", "000003", "000004")]
        self.evidence = {"as_of_date": "2026-12-15", "top1_selection": {
            "trade_date": "2026-12-15", "source_blob": "frozen",
            "items": [{"top1_code": x["code"]} for x in self.eligible] + [{"top1_code": None}]}}
        add_priority(self.evidence)
        self.rows = self.evidence["priority_assessment"]["items"]

    def project(self, eligible=None):
        return formal.model.project_priority(self.evidence, self.eligible if eligible is None else eligible)

    def test_scope_and_missing_prediction(self):
        self.eligible[0]["prediction"] = {"prediction_status": "UNAVAILABLE"}
        before = copy.deepcopy(self.evidence)
        self.assertIsNone(self.project([]))
        self.assertIsNone(self.project(self.eligible[:1]))
        kept = self.project(self.eligible[::2])
        self.assertEqual([(r["code"], r["rank"]) for r in kept["items"]], [("000003", 1), ("000001", 2)])
        self.assertEqual(before, self.evidence)
        for bad in ([self.eligible[0]] * 2, self.eligible + [{"code": "999999"}]):
            with self.assertRaisesRegex(ValueError, "PRIORITY_SCOPE"):
                self.project(bad)

    def test_observation_ties_and_insufficient(self):
        for r, tier in zip(self.rows, (1, 1, 2, None)):
            r.update(tier=tier, watch_only=True)
        result = self.project()
        self.assertEqual(result["status"], "OBSERVE_ONLY")
        self.assertEqual([(r["code"], r["rank"]) for r in result["items"]],
                         [("000003", 1), ("000004", 1), ("000002", 2), ("000001", None)])
        result = self.project(self.eligible[:2])
        self.assertEqual(result["status"], "INSUFFICIENT")
        self.assertTrue(all(r["rank"] is None for r in result["items"]))
        self.assertEqual([r["comparable"] for r in result["items"]], [True, False])

    def test_invalid_payloads(self):
        for change in ({"tier": True}, {"tier": None}, {"tier": 5}, {"watch_only": True},
                       {"watch_only": 1}, {"code": "000003"}, {"risk": " "}, {"prediction": 1}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "PRIORITY"):
                evidence = copy.deepcopy(self.evidence)
                evidence["priority_assessment"]["items"][0].update(change)
                formal.model.project_priority(evidence, self.eligible)
        for key in ("trade_date", "source_blob", "items"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "PRIORITY"):
                evidence = copy.deepcopy(self.evidence)
                evidence["priority_assessment"][key] = [] if key == "items" else "stale"
                formal.model.project_priority(evidence, self.eligible)
        del self.evidence["priority_assessment"]
        with self.assertRaisesRegex(ValueError, "PRIORITY"):
            self.project()

    def test_recovery_insertion_keeps_previous_relative_order_and_facts(self):
        original = self.eligible[::2]
        prior = {"eligible": original, "cross_industry_priority": self.project(original)}
        self.assertEqual(self.project()["status"], "RANKED")
        formal.model.validate_published_priority(prior, self.evidence)
        self.rows[1]["tier"], self.rows[3]["tier"] = 4, 2
        with self.assertRaisesRegex(ValueError, "PRIORITY_RESULT_MISMATCH"):
            formal.model.validate_published_priority(prior, self.evidence)
        self.rows[1]["tier"], self.rows[3]["tier"] = 2, 4
        self.rows[3]["reason"] = "changed"
        with self.assertRaisesRegex(ValueError, "PRIORITY_RESULT_MISMATCH"):
            formal.model.validate_published_priority(prior, self.evidence)

    def test_missing_extra_and_mistyped_publication(self):
        result = {"eligible": self.eligible}
        with self.assertRaisesRegex(ValueError, "PRIORITY_RESULT_MISMATCH"):
            formal.model.validate_published_priority(result, self.evidence)
        result["cross_industry_priority"] = self.project()
        result["cross_industry_priority"]["items"][0]["rank"] = True
        with self.assertRaisesRegex(ValueError, "PRIORITY_RESULT_MISMATCH"):
            formal.model.validate_published_priority(result, self.evidence)
        result["eligible"] = []
        with self.assertRaisesRegex(ValueError, "PRIORITY_RESULT_MISMATCH"):
            formal.model.validate_published_priority(result, self.evidence)


if __name__=="__main__":
    unittest.main()
