"""Read-only comparison on immutable historical industry manifests.

Uses current production hard filters, financial score, compact opportunity,
history validation and sole TOP5 ranker. Baseline removes only the additive
transition-quality evidence. No model research, future returns or publication.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_full_market_price_structure as technical
import build_trend_buy_manual_research as builder
import prepare_trend_buy_candidates as intake
import trend_buy_prescreen_core as core


def replay(root, day, industry, expected_slots, finance_mode):
    index = core.read_json(root / "data/low_risk/index.json")
    handoff = core.read_json(root / "research/trend_handoff.json")
    assert index["trade_date"] == handoff["trade_date"] == day
    assert index["validation"]["status"] == "passed"
    assert industry in {code for signal in handoff["signals"] for code in signal["industry_codes"]}
    rows = core.frozen_industry_rows(root, index, industry, day)
    finance_path = root / "data/research/core_profit_refresh_latest.json"
    records = {}
    stamp = None
    if finance_mode == "frozen":
        finance = core.read_json(finance_path)
        stamp = intake.validate_financial_source(finance, day)
        records = finance["records"]
    else:
        assert finance_mode == "historical_fields"
    patched = []
    hard_rejected = {}
    financial_verified = 0
    for original in rows:
        patch, reason = intake.validated_core_patch(original, records.get(original["code"]), day)
        verified = reason in ("VALIDATED", "NO_NEW_FIELDS")
        financial_verified += int(verified)
        row = {**original, **patch}
        if verified:
            row["financial_publication_date_verified"] = True
        fail = builder.hard_reason(row)
        if fail:
            hard_rejected[row["code"]] = fail
        else:
            patched.append(row)
    # Only the price-structure evidence path used for TOP5 is needed here.
    # base_metrics computes the original phase, higher_low and fresh_break;
    # classify() adds unrelated trade annotations, not score inputs.
    technical.HISTORY_DIR = root / "data/history_shards"
    technical.load_prefix_history.cache_clear()
    baseline, upgraded = [], []
    improved_codes = []
    for row, scores in zip(patched, builder.scores(patched)):
        code = row["code"]
        bars = [r for r in technical.rows_for(code) if r["date"] <= day][-65:]
        shape = technical.base_metrics(code, row["name"], bars,
                                       {"price": row["price"]}, day, min_points=65)
        assert "prescreen_transition_quality" not in shape
        old, old_reason = builder.compact_opportunity(shape, day)
        quality = (technical.transition_quality_evidence(bars, shape["trend_phase"])
                   if shape.get("data_status")=="verified" else None)
        enriched = {**shape, **({"prescreen_transition_quality":quality} if quality else {})}
        new, new_reason = builder.compact_opportunity(enriched, day)
        if shape.get("data_status") == "verified" and (
            not builder.pos(row.get("price")) or
            abs(row["price"]-shape["current_price"]) > max(.011,row["price"]*.001)
        ):
            old = new = None
            old_reason = new_reason = "FROZEN_PRICE_MISMATCH"
        assert old_reason == new_reason
        assert (old is None) == (new is None)
        if old is not None:
            assert old["trend_phase"] == new["trend_phase"]
            delta = new["price_structure_score"] - old["price_structure_score"]
            if delta:
                assert old["trend_phase"] == "TRANSITION" and abs(delta-.221) < 1e-8
                improved_codes.append(code)
            else:
                assert old == new
        base = {"code": code, "industry_code": industry, "fundamental_score": scores[0]}
        baseline.append({**base, "opportunity": old, "excluded_reason": old_reason})
        upgraded.append({**base, "opportunity": new, "excluded_reason": new_reason})
    old_entries, old_exclusions = core.select_company_rows(
        patched, baseline, day, root, {})
    new_entries, new_exclusions = core.select_company_rows(
        patched, upgraded, day, root, {})
    assert old_exclusions == new_exclusions
    assert [r["code"] for r in old_entries] == [r["code"] for r in new_entries]
    for a,b in zip(old_entries,new_entries):
        assert {k:v for k,v in a.items() if k!="price_structure_score"} == {
            k:v for k,v in b.items() if k!="price_structure_score"}
    old_selected, _ = core.rank_entry_first(deepcopy(old_entries))
    new_selected, _ = core.rank_entry_first(deepcopy(new_entries))
    old_codes = [r["code"] for r in old_selected]
    new_codes = [r["code"] for r in new_selected]
    changes = len(set(new_codes)-set(old_codes))
    result = {"date":day,"industry":industry,"finance_mode":finance_mode,
              "f10_snapshot_asof":stamp,"f10_verified_count":financial_verified,
              "universe":len(rows),"hard_eligible":len(patched),
              "comparable":len(old_entries),"hard_rejected":hard_rejected,
              "history_exclusions":old_exclusions,"improved_codes":improved_codes,
              "baseline":old_codes,"upgraded":new_codes,"replacement_seats":changes,
              "order_changed":old_codes!=new_codes}
    print("TRANSITION_76_HISTORICAL_INDUSTRY",json.dumps(result,ensure_ascii=False),flush=True)
    assert len(old_codes)==len(new_codes)==expected_slots,"HISTORICAL_BASELINE_SLOT_COUNT_MISMATCH"
    assert changes==0,"HISTORICAL_TRANSITION_76_MEMBERSHIP_CHANGED"
    # Identical membership means identical equal-weight 1/3/5-day excess returns
    # whenever mature and measured on the same peer pool. No future prices needed.


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("day")
    p.add_argument("industry")
    p.add_argument("expected_slots",type=int)
    p.add_argument("finance_mode",choices=("historical_fields","frozen"))
    a=p.parse_args()
    replay(a.root,a.day,a.industry,a.expected_slots,a.finance_mode)
