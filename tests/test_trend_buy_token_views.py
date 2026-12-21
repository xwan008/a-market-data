import copy
import json
import unittest

from scripts import trend_buy_token_views as p

REF = "5522042839bb621255b0c5dc01764e6e8635ccd4"


class TestTrendBuyTokenViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = p.git_bytes(REF, p.ADMISSION)
        cls.f = p.git_bytes(REF, p.FORMAL)
        cls.h = p.git_bytes(REF, p.HANDOFF)
        cls.e = p.git_bytes(REF, p.EVIDENCE)
        cls.up = p.git_bytes(REF, "research/trend_handoff.json")
        cls.idx = p.git_bytes(REF, "data/low_risk/index.json")

    def report(self, **kwargs):
        data = dict(formal_raw=self.f, handoff_raw=self.h, admission_raw=self.raw,
                    evidence_raw=self.e, upstream_raw=self.up, index_raw=self.idx)
        return p.publication_view(**(data | kwargs))

    def test_replay_after_weekly_refresh_uses_original_publication(self):
        published = "3353251ad892180d3833041423d022024fea8c40"
        refreshed = "38a948ab6ae5ad6751e72527a6a61612668d27a9"
        report = p.replay(refreshed, "both")
        self.assertEqual(report["publication_commit"], published)
        self.assertEqual(report["trade_date"], "2026-12-18")
        self.assertEqual(report["monitoring_codes"],
                         ["603068", "002801", "002850", "002812", "002979", "603283"])
        self.assertNotIn("publication_commit", p.replay(refreshed, "fund"))

    def test_dec09_actual_failed_handoff_normalizes_to_repaired_result(self):
        failed = "4dc03d35f451c573216a66a389eb6b637cf9e168"
        repaired = "7a48415bd8a30c392fa2ebc40fc9d4213d9d09a2"
        published = "ba7ecf1a17345d69a03908473e93d9c2f5ff1376"
        raw = p.git_bytes(failed, p.ADMISSION)
        evidence_raw = p.git_bytes(failed, p.EVIDENCE)
        evidence = json.loads(evidence_raw)
        self.assertEqual(p.blob(raw), evidence["top1_selection"]["source_blob"])
        missing = [code for item in evidence["top1_selection"]["items"]
                   for code in item["candidate_codes"]
                   if "frozen_fund_ref" not in item["research_matrix"][code]["A"]]
        self.assertEqual(len(missing), 4)
        expected = p.normalize_evidence(raw, json.loads(p.git_bytes(repaired, p.EVIDENCE)))
        normalized = p.normalize_evidence(raw, evidence)
        self.assertEqual(normalized, expected)
        self.assertEqual(evidence, json.loads(evidence_raw))
        p.funds.validate_selections(json.loads(raw), normalized["top1_selection"])
        # Recreate a publication whose provenance binds the original model
        # submission, without altering the selection or decisions.
        f = json.loads(p.git_bytes(published, p.FORMAL))
        original = copy.deepcopy(f)
        f["fresh_mainline_provenance"]["company_review_sha"] = p.blob(evidence_raw)
        f_raw = json.dumps(f,ensure_ascii=False).encode()
        handoff = json.loads(p.git_bytes(published, p.HANDOFF))
        handoff["source_formal_blob_sha"] = p.blob(f_raw)
        h_raw = json.dumps(handoff,ensure_ascii=False).encode()
        report = p.publication_view(f_raw,h_raw,raw,evidence_raw,
            upstream_raw=p.git_bytes(published,"research/trend_handoff.json"),
            index_raw=p.git_bytes(published,"data/low_risk/index.json"))
        self.assertEqual(report["monitoring_codes"], ["603233"])
        self.assertEqual(f["top1_decisions"], original["top1_decisions"])

    def test_columnar_semantics(self):
        rows = [{"d": "a", "v": None}, {"d": "b", "v": 0},
                {"d": "c", "v": False}, {"d": "d"}, {"d": "e", "v": 1.0}, {}]
        self.assertEqual(p.canonical(p.unpack(p.pack(rows))), p.canonical(rows))
        self.assertEqual(p.unpack(p.pack([])), [])
        with self.assertRaises(ValueError):
            p.unpack([{"columns": ["a", "a"], "rows": [[1, 2]]}])
        with self.assertRaises(ValueError):
            p.unpack([{"columns": ["a"], "rows": [[]]}])

    def test_real_roundtrip(self):
        view = p.fund_view(self.raw)
        self.assertEqual(view["source_admission_blob"], p.blob(self.raw))
        self.assertEqual(p.canonical(p.restore_admission(view)),
                         p.canonical(json.loads(self.raw)))
        self.assertLess(len(p.compact(view)), len(p.compact(json.loads(self.raw))))

    def test_fund_failure_preserved(self):
        a = json.loads(self.raw)
        g = a["fund_flow"]["groups"][0]
        g.update(status="INCOMPLETE", provider=None, stocks={},
                 attempts=[{"provider": provider, "errors": ["simulated failure"]}
                           for provider in p.funds.PROVIDERS])
        raw = p.compact(a).encode()
        self.assertEqual(p.canonical(p.restore_admission(p.fund_view(raw))), p.canonical(a))
        a["fund_flow"]["trade_date"] = "1999-01-01"
        with self.assertRaises(ValueError):
            p.fund_view(p.compact(a).encode())

    def test_objective_scope_and_admission_binding(self):
        admission=json.loads(self.raw)
        original={k:v for k,v in admission.items() if k not in ("fund_flow","manual_rerun_request_id")}
        groups=[{"industry_code":g["industry_code"],"companies":[
            {"code":code,"prescreen":{"code":code,"asof_date":admission["trade_date"]},
             "prescreen_audit":{"code":code},"frozen_company":{"code":code}}
            for code in g["selected_codes"]]} for g in admission["industries"]]
        snapshot={"admission":original,"groups":groups}
        self.assertEqual(p.validate_objective(snapshot,admission),groups)
        bad=copy.deepcopy(snapshot)
        bad["admission"]["trade_date"]="1999-01-01"
        with self.assertRaises(ValueError):
            p.validate_objective(bad,admission)
        bad=copy.deepcopy(snapshot)
        next(g for g in bad["groups"] if g["companies"])["companies"].pop()
        with self.assertRaises(ValueError):
            p.validate_objective(bad,admission)

    def test_log_transport_exact(self):
        import contextlib
        import hashlib
        import io
        view=self.report()
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            p.emit_view_log(view)
        lines=out.getvalue().splitlines()
        manifest=json.loads(lines[0].split(" ",1)[1])
        chunks=[json.loads(x.split(" ",1)[1]) for x in lines[1:-1]]
        self.assertEqual([x["i"] for x in chunks],list(range(manifest["chunks"])))
        raw="".join(x["text"] for x in chunks)
        self.assertEqual(hashlib.sha256(raw.encode()).hexdigest(),manifest["sha256"])
        self.assertEqual(lines[-1],"TREND_BUY_VIEW_END "+manifest["sha256"])
        self.assertEqual(raw,p.compact(view))

    def test_report_run_id_and_readback_guards(self):
        from unittest.mock import patch
        raw={p.FORMAL:self.f,p.HANDOFF:self.h,p.ADMISSION:self.raw,p.EVIDENCE:self.e,
             "research/trend_handoff.json":self.up,"data/low_risk/index.json":self.idx}
        run_id=json.loads(self.f)["fresh_mainline_provenance"]["github_actions_run_id"]
        with patch.object(p,"checked_main_bytes",return_value=("local","remote",raw)):
            self.assertTrue(p.report_readback(run_id)["live_readback_verified"])
            with self.assertRaisesRegex(ValueError,"REPORT_ACTIONS_RUN_MISMATCH"):
                p.report_readback("wrong")
        with patch.object(p,"git_bytes",side_effect=[b"a",b"b"]), \
             patch.object(p.subprocess,"check_output",side_effect=["local","remote"]):
            with self.assertRaisesRegex(ValueError,"MAIN_READBACK_MISMATCH"):
                p.checked_main_bytes([p.FORMAL])

    def test_report_and_tamper(self):
        r = self.report()
        self.assertFalse(r["live_readback_verified"])
        self.assertEqual(r["monitoring_codes"], [x["code"] for x in json.loads(self.h)["items"]])
        self.assertEqual([g["python_top5"] for g in r["groups"]],
                         json.loads(self.raw)["industries"])
        # A modified raw blob (even whitespace only) is not the verified source.
        with self.assertRaises(ValueError):
            self.report(admission_raw=self.raw + b" ")
        with self.assertRaises(ValueError):
            self.report(evidence_raw=self.e + b" ")
        with self.assertRaises(ValueError):
            self.report(formal_raw=self.f + b" ")
        with self.assertRaises(ValueError):
            self.report(index_raw=self.idx + b" ")
        h = json.loads(self.h)
        h["items"].reverse()
        with self.assertRaises(ValueError):
            self.report(handoff_raw=p.compact(h).encode())

    def test_report_matches_selection_by_industry_in_frozen_order(self):
        evidence = json.loads(self.e)
        evidence["top1_selection"]["items"].reverse()
        e_raw = p.compact(evidence).encode()
        formal = json.loads(self.f)
        formal["model_top1_selection"]["items"].reverse()
        formal["fresh_mainline_provenance"]["company_review_sha"] = p.blob(e_raw)

        def report():
            f_raw = p.compact(formal).encode()
            handoff = json.loads(self.h)
            handoff["source_formal_blob_sha"] = p.blob(f_raw)
            return self.report(formal_raw=f_raw, handoff_raw=p.compact(handoff).encode(),
                               evidence_raw=e_raw)

        expected = self.report()
        actual = report()
        self.assertEqual(actual["groups"], expected["groups"])
        self.assertEqual(actual["monitoring_codes"], expected["monitoring_codes"])
        formal["top1_decisions"][0]["candidate_codes"].reverse()
        with self.assertRaisesRegex(ValueError, "DECISION_SCOPE_MISMATCH"):
            report()

    def test_report_keeps_selection_and_comparison(self):
        r = self.report()
        f = json.loads(self.f)
        for group, item, decision in zip(r["groups"], f["model_top1_selection"]["items"],
                                         f["top1_decisions"]):
            self.assertEqual(group["top1_code"], item["top1_code"])
            self.assertEqual(group["dynamic_comparison"], item.get("dynamic_comparison"))
            self.assertEqual(group["comparison_reasons"], item.get("comparison_reasons"))
            self.assertEqual(group["strongest_counter"], item.get("strongest_counter"))
            candidate = dict(decision["candidate"])
            candidate.pop("prediction")
            self.assertEqual(group["candidate"], candidate)
        self.assertNotIn("prediction", p.compact(r))
        self.assertNotIn("价格预测", p.compact(r))


if __name__ == "__main__":
    unittest.main()
