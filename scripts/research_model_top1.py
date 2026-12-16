#!/usr/bin/env python3
"""Validate frozen TOP5 evidence and evaluate only the locked TOP1.

Produces research eligibility and a single price forecast; publication is separate.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path

TRANSMISSION = {"SUPPORTED", "EARLY_EVIDENCE", "UNCERTAIN", "NOT_SUPPORTED"}

VERSION = "V1.6-R1"
GATES = ("input_verified", "five_categories_searched", "core_flow_verified",
         "fact_quality_verified", "dynamic_comparison_complete", "counterevidence_checked")
DIMENSIONS = ("trend_structure", "fund_flow", "quarterly_profit")
AUDIT = ("fresh_company_research", "working_set_frozen", "pre_screen_coverage",
         "company_research_coverage", "structure_same_day", "no_future_evidence",
         "json_schema_valid")
PLAN_FIELDS = ("setup_type", "entry_zone", "max_entry_price", "entry_trigger",
               "invalidation_price", "invalidation_rule", "initial_risk_pct",
               "upside_to_resistance_R", "exit_plan")


def require(condition, error):
    if not condition:
        raise ValueError(error)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def git_blob_sha(raw):
    return hashlib.sha1(("blob %d\0" % len(raw)).encode() + raw).hexdigest()


def positive(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>0


def valid_code(value):
    return isinstance(value, str) and len(value) == 6 and value.isascii() and value.isdigit()


def expand_evidence_sources(evidence):
    """Resolve shared source URLs once, without changing any research verdict.

    Matrix sources may reference the zero-based source_materials index in
    the same company's review. Literal distinct sources and historical URL
    lists retain their meaning. The formal result always contains full URLs.
    """
    result = copy.deepcopy(evidence)
    reviews = {row["code"]: row.get("source_materials", [])
               for row in result.get("reviews", [])}
    for pick in result.get("top1_selection", {}).get("items", []):
        for code, cells in pick.get("research_matrix", {}).items():
            for category, cell in cells.items():
                sources = cell.get("sources")
                if not isinstance(sources, list):
                    continue
                expanded = []
                for value in sources:
                    if isinstance(value, str):
                        expanded.append(value)
                        continue
                    materials = reviews.get(code, [])
                    require(type(value) is int and 0 <= value < len(materials),
                            "INVALID_RESEARCH_SOURCE_REFERENCE:" + code + ":" + category)
                    source = materials[value]
                    require(source.get("category") == category and nonempty(source.get("url"))
                            and source["url"].startswith("https://"),
                            "RESEARCH_SOURCE_REFERENCE_CATEGORY_OR_URL:" + code + ":" + category)
                    expanded.append(source["url"])
                cell["sources"] = expanded
    return result


def validate_pick(pick, roster):
    require(pick.get("candidate_codes") == roster, "FROZEN_ROSTER_OR_ORDER_MISMATCH")
    status, code = pick.get("status"), pick.get("top1_code")
    require("top1_code" in pick, "TOP1_FIELD_REQUIRED")
    require(nonempty(pick.get("reason")), "MISSING_SELECTION_OR_ABSTENTION_REASON")
    if status in ("INCOMPLETE", "NO_SELECTION"):
        require(code is None, "ABSTENTION_MUST_NOT_SELECT")
        return
    require(status == "COMPLETE" and code in roster, "INVALID_TOP1_SELECTION")
    gates = pick.get("completion_gate") or {}
    require(all(gates.get(k) is True for k in GATES), "MODEL_COMPLETION_GATE_FAILED")
    matrix = pick.get("research_matrix") or {}
    dynamic = pick.get("dynamic_comparison") or {}
    require(set(matrix) == set(roster) == set(dynamic), "MODEL_COMPARISON_SCOPE_MISMATCH")
    for symbol in roster:
        cells = matrix[symbol]
        require(set(cells) == set("ABCDE"), "INCOMPLETE_RESEARCH_MATRIX")
        for category, cell in cells.items():
            allowed = ("VERIFIED_FACT",) if category == "A" else ("VERIFIED_FACT", "NO_NEW_VERIFIED_EVENT")
            require(cell.get("status") in allowed and bool(cell.get("sources")),
                    "RESEARCH_CATEGORY_NOT_VERIFIED:" + symbol + ":" + category)
        require(all(nonempty(dynamic[symbol].get(k)) for k in DIMENSIONS),
                "DYNAMIC_COMPARISON_MISSING:" + symbol)
    reasons = pick.get("comparison_reasons") or {}
    require(set(reasons) == set(roster) - {code} and all(nonempty(v) for v in reasons.values()),
            "OTHER_CANDIDATE_REASONS_MISSING")
    require(nonempty(pick.get("strongest_counter")) and nonempty(pick.get("falsifier")),
            "COUNTEREVIDENCE_OR_FALSIFIER_MISSING")
    require(not pick.get("material_conflicts"), "UNRESOLVED_MATERIAL_CONFLICT")
    require(not any(k in pick for k in PLAN_FIELDS), "MODEL_MUST_NOT_SUPPLY_TRADE_PLAN")



def industry_health(handoff):
    """Scope every observation to its industry before comparing protection levels."""
    if __package__:
        from .validate_theme_handoff_routes import routes_by_industry
        from .trend_health import PROTECTION_RANK
    else:
        from validate_theme_handoff_routes import routes_by_industry
        from trend_health import PROTECTION_RANK
    result = {}
    for industry, signals in routes_by_industry(handoff["signals"]).items():
        observations = []
        for signal in signals:
            observation = signal.get("theme_health")
            if observation is None:
                continue
            item = {k: v for k, v in observation.items() if k != "confirmed_core_industry_codes"}
            if observation["status"] == "ASSESSED" and industry not in observation["confirmed_core_industry_codes"]:
                item.update(status="OUTSIDE_CONFIRMED_CORE", health="未评估", protection_status="待评估",
                            protection_change_vs_previous_observation="NOT_COMPARABLE",
                            reason="该三级行业不在本轮健康度的核心样本内。")
            observations.append(item)
        if not observations:
            continue
        require(len(observations) == len(signals), "INCOMPLETE_HEALTH_HANDOFF")
        if len(signals) == 1:
            result[industry] = observations[0]
            continue
        sources = [dict(row, trend_name=signal["trend_name"])
                   for signal, row in zip(signals, observations)]
        # Never combine one theme's label with a different theme's change or rationale.
        selected = max(sources, key=lambda row: PROTECTION_RANK.get(row["protection_status"], -1))
        result[industry] = dict(selected, primary_trend_name=signals[0]["trend_name"], sources=sources)
    return result


def bind_priority_health(evidence, handoff):
    """The model acknowledges one label. Resolve all facts from the frozen handoff."""
    assessment = evidence.get("priority_assessment")
    if not assessment:
        return
    require(handoff["trade_date"] == evidence["as_of_date"], "PRIORITY_HEALTH_DATE")
    observations = industry_health(handoff)
    by_code = {p["top1_code"]: p["industry_code"] for p in evidence["top1_selection"]["items"]
               if p["top1_code"] is not None}
    for row in assessment["items"]:
        item = observations.get(by_code.get(row["code"]))
        if item is None:
            require(not observations and "theme_health" not in row and "protection_status" not in row,
                    "PRIORITY_HEALTH_UNBOUND")
            continue
        require("theme_health" not in row and row.pop("protection_status", None) == item["protection_status"],
                "PRIORITY_HEALTH_MISMATCH:" + row["code"])
        require(item["protection_status"] != "退出" or row.get("watch_only") is True,
                "PRIORITY_EXIT_OBSERVE_ONLY")
        row["theme_health"] = item


def normalize_evidence(admission_raw, evidence, *, handoff=None):
    """Resolve references to frozen handoff facts, company sources and fund records.

    Never change a supplied reference, status, source, research claim or pick.
    Require an exact admission binding, existing verified fund evidence and
    a complete model comparison before deriving a missing reference.
    """
    result = expand_evidence_sources(evidence)
    if handoff is not None:
        bind_priority_health(result, handoff)
    selections = result["top1_selection"]
    missing = [(p, code, p["research_matrix"][code]["A"])
               for p in selections["items"] if p["status"] == "COMPLETE"
               for code in p["candidate_codes"]
               if "frozen_fund_ref" not in p["research_matrix"][code]["A"]]
    if not missing:
        return result
    try:
        from . import freeze_trend_buy_fund_flow as funds
    except ImportError:
        import freeze_trend_buy_fund_flow as funds
    admission = json.loads(admission_raw)
    day = admission["trade_date"]
    require(selections.get("source_blob") == git_blob_sha(admission_raw),
            "ADMISSION_BLOB_MISMATCH")
    require(day == selections.get("trade_date") == result.get("as_of_date"),
            "ASOF_DATE_MISMATCH")
    require(result.get("explicit_no_prior_formal_or_archive_input") is True
            and selections.get("prompt_version") == VERSION
            and admission.get("prescreen_version") == "CANONICAL",
            "FRESH_EVIDENCE_REQUIRED")
    require("fund_flow" in admission, "FUND_SNAPSHOT_REQUIRED")
    statuses = funds.validate(admission, admission["fund_flow"])
    groups = {g["industry_code"]: g for g in admission["fund_flow"]["groups"]}
    rosters = {g["industry_code"]: g["selected_codes"] for g in admission["industries"]}
    picks = {p["industry_code"]: p for p in selections["items"]}
    require(len(picks) == len(selections["items"]) == len(rosters)
            and set(picks) == set(rosters), "SELECTION_GROUP_MISMATCH")
    for industry, pick in picks.items():
        validate_pick(pick, rosters[industry])
    admission_url = ("https://github.com/xwan008/a-market-data/blob/main/"
                     "research/trend_buy_candidates/latest.json")
    for pick, code, cell in missing:
        industry = pick["industry_code"]
        require(statuses.get(industry) == "VERIFIED", "FUND_GROUP_NOT_VERIFIED:" + industry)
        stock = groups[industry]["stocks"][code]
        sources = cell["sources"]
        allowed = set(stock["sources"]) | {admission_url}
        require(isinstance(sources, list) and any(
            isinstance(url, str) and url in allowed for url in sources),
            "MODEL_FROZEN_FUND_SOURCE_REQUIRED:" + code)
        cell["frozen_fund_ref"] = "fund_flow.groups/" + industry + "/stocks/" + code
    funds.validate_selections(admission, selections)
    return result

PRIORITY_TEXT = {"sector", "structure", "funds", "reason", "risk", "condition"}


def validate_priority_assessment(evidence):
    """Validate the comparison of locked picks, independently of their later eligibility."""
    selection = evidence["top1_selection"]
    picks = [p["top1_code"] for p in selection["items"] if p["top1_code"] is not None]
    codes = set(picks)
    require(len(codes) == len(picks), "PRIORITY_DUPLICATE_PICK")
    if len(codes) < 2:
        require("priority_assessment" not in evidence, "PRIORITY_UNEXPECTED")
        return {}
    assessment = evidence.get("priority_assessment")
    require(isinstance(assessment, dict) and set(assessment) == {"trade_date", "source_blob", "items"}
            and assessment["trade_date"] == selection["trade_date"] == evidence["as_of_date"]
            and assessment["source_blob"] == selection["source_blob"]
            and isinstance(assessment["items"], list), "PRIORITY_BINDING_MISMATCH")
    rows, active, watch = {}, set(), set()
    for row in assessment["items"]:
        require(isinstance(row, dict) and set(row) - {"theme_health"} == PRIORITY_TEXT | {"code", "tier", "watch_only"}
                and all(nonempty(row[k]) for k in PRIORITY_TEXT)
                and type(row["watch_only"]) is bool, "PRIORITY_INVALID_EVIDENCE")
        code, tier = row["code"], row["tier"]
        require(nonempty(code) and code in codes and code not in rows, "PRIORITY_SCOPE_MISMATCH")
        require((tier is None and row["watch_only"]) or (type(tier) is int and tier > 0),
                "PRIORITY_INVALID_TIER")
        if tier is not None:
            (watch if row["watch_only"] else active).add(tier)
        rows[code] = row
    require(rows.keys() == codes, "PRIORITY_SCOPE_MISMATCH")
    tiers = active | watch
    require(tiers == set(range(1, len(tiers) + 1))
            and (not watch or max(active, default=0) < min(watch)), "PRIORITY_INVALID_ORDER")
    return rows


def project_priority(evidence, eligible):
    """Keep only verified identities. Compact tiers and preserve industry order within ties."""
    rows = validate_priority_assessment(evidence)
    codes = [item["code"] for item in eligible]
    if len(codes) < 2:
        return None
    require(len(set(codes)) == len(codes) and set(codes) <= rows.keys(), "PRIORITY_SCOPE_MISMATCH")
    selected = [rows[code] for code in codes]
    comparable = [r["tier"] for r in selected if r["tier"] is not None]
    ranks = {}
    if len(comparable) < 2:
        status = "INSUFFICIENT"
    else:
        status = "OBSERVE_ONLY" if all(r["watch_only"] for r in selected) else "RANKED"
        ranks = {tier: n for n, tier in enumerate(sorted(set(comparable)), 1)}
    items = []
    for row in sorted(selected, key=lambda r: r["tier"] or len(rows) + 1):
        item = row.copy()
        tier = item.pop("tier")
        item.update(rank=ranks.get(tier), comparable=tier is not None)
        items.append(item)
    return {"status": status, "items": items}


def validate_published_priority(result, evidence):
    expected = project_priority(evidence, result["eligible"])
    key = "cross_industry_priority"
    require((key in result) == (expected is not None)
            and json.dumps(result.get(key), sort_keys=True, allow_nan=False)
            == json.dumps(expected, sort_keys=True, allow_nan=False), "PRIORITY_RESULT_MISMATCH")


def price_only_decision(c, s, day, packet, pick):
    """Retain only research eligibility/data gates; never assess trade admission."""
    try:
        from . import trend_buy_price_prediction as predictor
    except ImportError:
        import trend_buy_price_prediction as predictor
    code = c["code"]
    s = s or {}
    transmission = c.get("transmission")
    if transmission == "NOT_SUPPORTED" or c.get("filter_passed") is False:
        status, reason = "EXCLUDED", "主题传导被证伪或公司硬过滤失败"
    elif transmission not in ("SUPPORTED", "EARLY_EVIDENCE") or not c.get("theme_link_verified"):
        status, reason = "UNVERIFIED", "主题或关键研究证据不可靠"
    elif c.get("material_risk_unresolved"):
        status, reason = "UNVERIFIED", "重大财务或信息风险未解除"
    elif (s.get("data_status") != "verified" or s.get("data_date") != day
          or s.get("history_points", 0) < 65):
        status, reason = "UNVERIFIED", "同日完整技术数据不足"
    elif not s.get("low_risk_eligible"):
        status, reason = "EXCLUDED", "公司风险提示，不符候选资格"
    elif (not all(positive(s.get(k)) for k in ("current_price","ma20","ma60"))
          or not positive(c.get("asof_price"))
          or abs(s["current_price"]-c["asof_price"]) > max(.011,s["current_price"]*.001)):
        status, reason = "UNVERIFIED", "冻结价格与同日技术事实未通过核验"
    elif s.get("trend_phase") == "FAILED":
        status, reason = "EXCLUDED", "已验证核心趋势结构破坏"
    else:
        status, reason = "ELIGIBLE", "研究证据与硬资格有效；价格预测不授权交易"
    candidate = {k: c.get(k) for k in (
        "code","company_name","industry_code","industry_name","trend_name","market_state",
        "trend_state","transmission","research_falsifier")}
    candidate["current_price"] = c.get("asof_price")
    candidate["trend_phase"] = s.get("trend_phase","TRANSITION")
    candidate["selection_reason"] = pick["reason"]
    candidate["strongest_counter"] = pick["strongest_counter"]
    candidate["falsifier"] = pick["falsifier"]
    candidate["prediction"] = None
    if status == "ELIGIBLE":
        p = packet if isinstance(packet, dict) else {}
        if p.get("as_of_date") != day or p.get("code") != code:
            p = {}
        if (not positive(p.get("close")) or abs(p["close"]-c["asof_price"]) > max(.011,p["close"]*.001)
            or not all(isinstance(p.get(k), str) and len(p[k])==40 for k in ("market_source_blob","history_source_blob"))):
            p = {}
        prediction = predictor.predict(code,day,p.get("close"),p.get("atr"),p.get("features"))
        prediction["market_source_blob"] = p.get("market_source_blob")
        prediction["history_source_blob"] = p.get("history_source_blob")
        prediction["model_source_blob"] = predictor.SOURCE_MODEL_BLOB
        prediction["source_close"] = p.get("close")
        prediction["source_atr"] = p.get("atr")
        prediction["source_features"] = p.get("features")
        candidate["prediction"] = prediction
    return {"candidate_status":status, "candidate_reason":reason, "candidate":candidate,
            "monitoring_eligible":status=="ELIGIBLE"}
    
def run(admission_raw, research, structure, selections, *, protected_decisions=None):
    admission = json.loads(admission_raw)
    day = admission.get("trade_date")
    require(isinstance(day, str) and len(day) == 10, "INVALID_TRADE_DATE")
    require(admission.get("prescreen_version") == "CANONICAL", "CANONICAL_ADMISSION_REQUIRED")
    require(selections.get("prompt_version") == VERSION, "MODEL_RULE_VERSION_MISMATCH")
    require(selections.get("source_blob") == git_blob_sha(admission_raw), "ADMISSION_BLOB_MISMATCH")
    require(day == selections.get("trade_date") == research.get("trade_date") ==
            structure.get("reference_trade_date"), "ASOF_DATE_MISMATCH")
    require(research.get("schema_version") == "trend_buy_research_v2" and
            research.get("prescreen_version") == "CANONICAL" and
            research.get("coverage_complete") is True and
            research.get("mode") == "MODEL_TOP1_RESEARCH", "VALIDATED_FRESH_RESEARCH_REQUIRED")
    require(all((research.get("publication_audit") or {}).get(k) is True for k in AUDIT),
            "UPSTREAM_RESEARCH_GATE_FAILED")
    require(structure.get("contract_id") == "a-share-low-risk-price-structure", "STRUCTURE_CONTRACT_MISMATCH")

    groups = admission["industries"]
    by_industry = {g["industry_code"]: g["selected_codes"] for g in groups}
    require(len(groups) == len(by_industry), "DUPLICATE_INDUSTRY")
    require(all(isinstance(c, list) and 0 <= len(c) <= 5 and
                all(valid_code(x) for x in c) and len(set(c)) == len(c)
                for c in by_industry.values()), "INVALID_FROZEN_ROSTER")
    for g in groups:
        if not g["selected_codes"]:
            require(g.get("admission_status")=="NO_CANDIDATES" and
                    g.get("reason")=="INSUFFICIENT_QUALIFIED_PEERS" and
                    type(g.get("comparable_peer_count")) is int and
                    0<=g["comparable_peer_count"]<3 and nonempty(g.get("trend_name")),
                    "INVALID_EMPTY_FROZEN_ROSTER")
    expected = {c: i for i, codes in by_industry.items() for c in codes}
    require(len(expected) == sum(map(len, by_industry.values())), "DUPLICATE_FROZEN_CODE")
    require(admission.get("selected_company_count") == len(expected), "ADMISSION_COUNT_MISMATCH")
    companies = research["companies"]
    reviewed = {c["code"]: c for c in companies}
    require(len(reviewed) == len(companies) == research.get("selected_company_count") == len(expected)
            and set(reviewed) == set(expected), "RESEARCH_SCOPE_MISMATCH")
    require(all(c.get("industry_code") == expected[code] and c.get("market_state") == "趋势确认"
                and nonempty(c.get("source_review")) for code, c in reviewed.items()),
            "RESEARCH_INDUSTRY_OR_CONFIRMATION_MISMATCH")
    picks = selections["items"]
    lookup = {p["industry_code"]: p for p in picks}
    require(len(lookup) == len(picks) and set(lookup) == set(by_industry), "SELECTION_GROUP_MISMATCH")
    # Validate all selections before calculating any forecast.
    for industry, roster in by_industry.items():
        validate_pick(lookup[industry], roster)
        require(not any(k in lookup[industry] for k in ("entry_assessment","prediction","prediction_zone")), "MODEL_MUST_NOT_SUPPLY_ENTRY_FIELDS")
        if not roster:
            require(lookup[industry]["status"]=="NO_SELECTION" and
                    lookup[industry]["reason"]=="INSUFFICIENT_QUALIFIED_PEERS",
                    "EMPTY_ROSTER_MUST_ABSTAIN")
    protected_decisions = protected_decisions or {}
    require(set(protected_decisions) <= set(by_industry), "PROTECTED_GROUP_SCOPE_MISMATCH")
    items = []
    for industry, roster in by_industry.items():
        pick = lookup[industry]
        code = pick["top1_code"]
        if industry in protected_decisions:
            locked = protected_decisions[industry]
            require(locked.get("industry_code") == industry and locked.get("candidate_codes") == roster
                    and locked.get("top1_code") == code and locked.get("selection_status") == pick["status"]
                    and locked.get("selection_reason") == pick["reason"], "PROTECTED_DECISION_MISMATCH")
            require("monitoring_eligible" in locked and "candidate_status" in locked, "LOCKED_DECISION_CONTRACT_MISMATCH")
            items.append(copy.deepcopy(locked))
            continue
        out = {"industry_code":industry, "candidate_codes":list(roster), "top1_code":code,
               "selection_status":pick["status"], "selection_reason":pick["reason"],
               "candidate_status":None, "candidate_reason":None, "candidate":None,
               "monitoring_eligible":False}
        if code is not None:
            out.update(price_only_decision(reviewed[code], (structure.get("companies") or {}).get(code),
                       day, (structure.get("prediction_inputs") or {}).get(code), pick))
        items.append(out)
    return {"schema_version":"model_top1_research_v2","prompt_version":VERSION,
            "trade_date":day,"source_blob":selections["source_blob"],"research_only":True,
            "production_eligible":False,"no_order":True,"no_replacement":True,
            "evaluated_count":sum(x["top1_code"] is not None for x in items),"items":items}



def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("admission", "research", "structure", "selections", "output"):
        p.add_argument("--" + flag, required=True)
    a = p.parse_args()
    paths = [Path(getattr(a, k)).resolve() for k in ("admission", "research", "structure", "selections")]
    out = Path(a.output).resolve()
    require(out not in paths and out.name.startswith("top1_model_research_") and
            out.suffix == ".json", "RESEARCH_OUTPUT_ONLY")
    # Do not permit writing under repository production research/data paths.
    root = Path(__file__).resolve().parents[1]
    require(not any(out.is_relative_to(root / k) for k in ("research", "data", "automation")),
            "PRODUCTION_OUTPUT_PATH_FORBIDDEN")
    raw = paths[0].read_bytes()
    result = run(raw, *(json.loads(path.read_bytes()) for path in paths[1:]))
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
