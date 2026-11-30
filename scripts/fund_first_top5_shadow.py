"""Read-only full eligible SW3 fund-first pilot. Never publishes admission."""
import argparse
import copy
import json
import time
from pathlib import Path
from unittest.mock import patch

import prepare_trend_buy_candidates as admission
import trend_buy_prescreen_core as pre
import freeze_trend_buy_fund_flow as flow

ROOT = Path(__file__).resolve().parents[1]


def full_scope(root):
    # Capture the exact evidence-complete peer set BEFORE the canonical five-seat cut.
    # The original ranker is still executed; A must match the frozen production roster.
    captured = {}
    original = pre.rank_entry_first

    def observe(entries, *args, **kwargs):
        result = original(entries, *args, **kwargs)
        if entries:
            code = entries[0]["industry_code"]
            if code in captured or any(e["industry_code"] != code for e in entries):
                raise ValueError("SHADOW_SCOPE_CONFLICT")
            captured[code] = copy.deepcopy(entries)
        return result

    with patch.object(pre, "rank_entry_first", observe):
        baseline = admission.prepare(root)
    frozen = admission.read(root / "research/trend_buy_candidates/latest.json")
    admission.validate_admission(root, frozen)
    if (baseline["trade_date"] != frozen["trade_date"]
            or baseline["source"] != frozen["source"]
            or baseline["industries"] != frozen["industries"]):
        raise ValueError("SHADOW_BASELINE_NOT_REPRODUCED")
    groups = []
    for group in baseline["industries"]:
        c = group["industry_code"]
        entries = captured[c]
        codes = sorted(e["code"] for e in entries)
        if len(codes) != len(set(codes)) or not set(group["selected_codes"]) <= set(codes):
            raise ValueError("SHADOW_SCOPE_INVALID")
        groups.append({"industry_code": c, "selected_codes": codes})
    if set(captured) != {g["industry_code"] for g in groups}:
        raise ValueError("SHADOW_SCOPE_COVERAGE")
    return baseline, captured, {"trade_date": baseline["trade_date"], "industries": groups}


def compare(entries, stocks, baseline):
    # Experimental fixed parameters; not accepted production weights.
    # 5 recent sessions and preceding 15 are non-overlapping.
    # Require complete 20-session history for EVERY peer; never impute missing money.
    if set(stocks) != {e["code"] for e in entries}:
        return {"status": "BLOCKED_SCOPE"}
    if any(len(s["daily"]) != 20 or s["windows"]["20"]["status"] != "VERIFIED"
           for s in stocks.values()):
        return {"status": "BLOCKED_20D_COVERAGE"}
    def pct(rows):
        return 100 * sum(x["main_net_cny"] for x in rows) / sum(x["amount_cny"] for x in rows)
    recent = [pct(stocks[e["code"]]["daily"][-5:]) for e in entries]
    prior = [pct(stocks[e["code"]]["daily"][:-5]) for e in entries]
    positive = [stocks[e["code"]]["windows"]["5"]["positive_days"] for e in entries]
    ranks = [pre.percentile(x) for x in (recent, prior, positive)]
    if any(v is None for a in ranks for v in a):
        return {"status": "BLOCKED_PEERS"}
    rows = []
    for i, e in enumerate(entries):
        f = .5*ranks[0][i] + .3*ranks[1][i] + .2*ranks[2][i]
        leader = e["leader_channel_score"]
        # existing leader score = 80% continuity + 20% fundamental.
        competition = .5*f + .5*leader
        entry = e["entry_channel_score"] if e["entry_channel_eligible"] else 0.0
        rows.append({"code": e["code"], "name": e["name"], "recent5_net_pct": recent[i],
                     "prior15_net_pct": prior[i], "positive_days5": positive[i],
                     "fund_score": f, "leader_score": leader, "entry_score": entry,
                     "entry_proxy_eligible": e["entry_channel_eligible"],
                     "C": competition, "B": .75*competition + .25*entry})
    def top(key):
        return [r["code"] for r in sorted(rows, key=lambda r: (-r[key], r["code"]))[:5]]
    b, c = top("B"), top("C")
    return {"status": "OBSERVATION_ONLY", "A": baseline, "B": b, "C": c,
            "B_new": sorted(set(b)-set(baseline)), "C_new": sorted(set(c)-set(baseline)),
            "peer_scores": rows}


def run(root):
    start = time.monotonic()
    baseline, captured, roster = full_scope(root)
    scan_seconds = round(time.monotonic()-start, 3)
    print("SHADOW_SCOPE", json.dumps({"date": roster["trade_date"],
          "groups": [{"industry_code": g["industry_code"], "full": len(g["selected_codes"])}
                     for g in roster["industries"]], "scan_seconds": scan_seconds}), flush=True)
    tick = time.monotonic()
    # Same existing collector, 3 workers, exact same-source group fallback.
    # Deliberately fresh full-scope load test; no separate recapture for B/C.
    snapshot = flow.build(root, roster)
    flow.validate_frozen(root, {**roster, "fund_flow": snapshot})
    elapsed = round(time.monotonic()-tick, 3)
    groups = []
    for old, g in zip(baseline["industries"], snapshot["groups"]):
        codes = g["candidate_codes"]
        stats = {"industry_code": g["industry_code"], "eligible": len(codes),
                 "hard_eligible": old["source_hard_eligible_count"],
                 "status": g["status"], "provider": g["provider"],
                 "verified": len(g["stocks"]),
                 "windows": {str(n): sum(s["windows"][str(n)]["status"] == "VERIFIED"
                            for s in g["stocks"].values()) for n in flow.WINDOWS},
                 "attempts": g["attempts"]}
        stats["comparison"] = compare(captured[g["industry_code"]], g["stocks"],
                                      old["selected_codes"]) if g["status"] == "VERIFIED" else {"status": "BLOCKED_FUNDS"}
        groups.append(stats)
    report = {"mode": "SHADOW_ONLY", "trade_date": roster["trade_date"],
              "source": baseline["source"], "production_count": baseline["selected_company_count"],
              "eligible_count": sum(len(g["selected_codes"]) for g in roster["industries"]),
              "scan_seconds": scan_seconds, "fund_seconds": elapsed,
              "groups": groups, "fund_snapshot": snapshot,
              "limitations": ["No trade authorization, no returns yet",
                              "B/C experimental weights, require 20 verified sessions",
                              "Fresh independent shadow acquisition; production not overwritten"]}
    print("SHADOW_RESULT", json.dumps({k:v for k,v in report.items() if k!="fund_snapshot"},
          ensure_ascii=False), flush=True)
    return report


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    output = args.output.resolve()
    # No possible overwrite of repository/production files.
    if ROOT == output or ROOT in output.parents:
        raise ValueError("SHADOW_OUTPUT_MUST_BE_OUTSIDE_REPO")
    report = run(ROOT)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n")
    if json.loads(output.read_text()) != report:
        raise ValueError("SHADOW_READBACK_MISMATCH")
    return 0 if all(g["status"]=="VERIFIED" and g["comparison"]["status"]=="OBSERVATION_ONLY"
                    for g in report["groups"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
