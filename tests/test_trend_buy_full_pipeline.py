"""Require complete review coverage for the frozen formal candidate set."""
import importlib.util
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def module(path,name):
    spec=importlib.util.spec_from_file_location(name,ROOT/"scripts"/path)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

builder=module("build_trend_buy_manual_research.py","trend_buy_builder")


class FreshReviewScopeTests(unittest.TestCase):
    def setUp(self):
        self.evidence={"reviews":[
            {"code":"A","transmission":"SUPPORTED"},
            {"code":"B","transmission":"EARLY_EVIDENCE"},
            {"code":"C","transmission":"NOT_SUPPORTED"}]}
        self.research={"companies":[{"code":"A"},{"code":"B"},{"code":"C"}],
                       "screen_audit":{"pre_screen_selected":[
                           {"code":"A"},{"code":"B"},{"code":"C"}]}}

    def test_negative_review_remains_in_frozen_research_scope(self):
        builder.validate_fresh_review_scope(self.evidence,self.research)

    def test_missing_selected_review_blocks(self):
        self.evidence["reviews"]=[r for r in self.evidence["reviews"] if r["code"]!="B"]
        with self.assertRaisesRegex(ValueError,"RESEARCH_SELECTED_REVIEW_MISSING"):
            builder.validate_fresh_review_scope(self.evidence,self.research)

    def test_extra_unselected_review_blocks_even_when_negative(self):
        self.evidence["reviews"].append({"code":"D","transmission":"NOT_SUPPORTED"})
        with self.assertRaisesRegex(ValueError,"RESEARCH_UNSELECTED_REVIEW_FORBIDDEN"):
            builder.validate_fresh_review_scope(self.evidence,self.research)

    def test_negative_selected_review_is_not_a_replacement_signal(self):
        self.evidence["reviews"][0]["transmission"]="NOT_SUPPORTED"
        builder.validate_fresh_review_scope(self.evidence,self.research)

    def test_duplicate_review_blocks(self):
        self.evidence["reviews"].append(dict(self.evidence["reviews"][0]))
        with self.assertRaisesRegex(ValueError,"RESEARCH_DUPLICATE_REVIEW"):
            builder.validate_fresh_review_scope(self.evidence,self.research)

    def test_duplicate_selected_blocks(self):
        self.research["companies"].append({"code":"A"})
        with self.assertRaisesRegex(ValueError,"RESEARCH_DUPLICATE_SELECTED"):
            builder.validate_fresh_review_scope(self.evidence,self.research)



if __name__=="__main__":
    unittest.main()
