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

    def test_report_keeps_selection_and_comparison(self):
        r = self.report()
        f = json.loads(self.f)
        for group, item, decision in zip(r["groups"], f["model_top1_selection"]["items"],
                                         f["top1_decisions"]):
            self.assertEqual(group["top1_code"], item["top1_code"])
            self.assertEqual(group["dynamic_comparison"], item.get("dynamic_comparison"))
            self.assertEqual(group["comparison_reasons"], item.get("comparison_reasons"))
            self.assertEqual(group["strongest_counter"], item.get("strongest_counter"))
            self.assertEqual(group["candidate"], decision["candidate"])


if __name__ == "__main__":
    unittest.main()
