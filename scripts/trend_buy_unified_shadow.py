"""Unified single-range research adapter; no production callers or writes."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from scripts import trend_buy_engine as engine
from scripts import trend_buy_entry_assessment as entry

VERSION = "UNIFIED_ENTRY_SHADOW_V1"
TICK = Decimal("0.001")


def d(x):
    return Decimal(str(x))


def rounded(x, mode):
    return float(x.quantize(TICK, rounding=mode))


def bounds(kind, s, current, stop, day):
    # T-day confirmed structure, not a forecast of tomorrow's shape.
    # Preserve original structural floors and slippage/extension caps.
    # Only the old close*0.995 price-generation floor is removed in research.
    if not engine.pos(stop):
        return None
    floor = d(s["breakout_level"]) * d("1.002") if kind == "BREAKOUT" else d(s["ma20"])
    ceiling = d(current) * (1 + d(engine.MAX_ENTRY_SLIPPAGE_PCT) / 100)
    if kind == "BREAKOUT":
        ceiling = min(ceiling, d(s["breakout_level"]) * d("1.025"))
    resistance = engine.verified_overhead(s, current, day)
    target = resistance["price"] if resistance else None
    risk_cap = d(stop) / (1 - d(engine.MAX_ENTRY_RISK_PCT) / 100)
    k = d(engine.MIN_UPSIDE_R)
    reward_cap = (d(target) + k*d(stop))/(1+k) if target is not None else None
    cap = min(ceiling, risk_cap, reward_cap) if reward_cap is not None else min(ceiling, risk_cap)
    lo = max(rounded(floor, ROUND_CEILING), rounded(d(stop)+TICK, ROUND_CEILING))
    hi = rounded(cap, ROUND_FLOOR)
    return {"lower":lo, "upper":hi, "stop":stop, "overhead":target,
            "overhead_verified":target is not None, "nonempty":lo <= hi,
            "structural_floor":rounded(floor, ROUND_CEILING),
            "slippage_structure_cap":rounded(ceiling, ROUND_FLOOR),
            "risk_cap":rounded(risk_cap, ROUND_FLOOR),
            "reward_cap":rounded(reward_cap, ROUND_FLOOR) if reward_cap is not None else None}


def valid_range(raw):
    return (isinstance(raw, list) and len(raw)==2 and
            all(engine.pos(x) for x in raw) and raw[0]<=raw[1])


def clip(raw, limits):
    if not valid_range(raw):
        return None, "INVALID_RANGE"
    if not limits or not limits["nonempty"]:
        return None, "NO_FEASIBLE_PRICE"
    lo, hi = raw
    if lo <= limits["stop"] or lo < limits["lower"]:
        return None, "LOWER_BELOW_CONFIRMED_BOUNDARY"
    # Inward precision rounding, never shift the lower bound to manufacture a pass.
    lo = rounded(d(lo), ROUND_CEILING)
    hi = rounded(min(d(hi), d(limits["upper"])), ROUND_FLOOR)
    return ([lo,hi], "PRICE_PASS") if lo <= hi else (None,"NO_FEASIBLE_PRICE")


def run_gate(c, s, day, review, raw=None, *, preflight=False):
    detail = {"limits":None, "price_check":"NOT_REACHED"}
    def factory(kind, structure, current, stop, trade_date):
        limits = bounds(kind, structure, current, stop, trade_date)
        detail["limits"] = limits
        if not limits or not limits["nonempty"]:
            detail["price_check"] = "NO_FEASIBLE_PRICE"
            return None
        if preflight:
            detail["price_check"] = "FEASIBLE_ENVELOPE_ONLY"
            return [limits["lower"],limits["upper"]]
        zone, reason = clip(raw, limits)
        detail["price_check"] = reason
        return zone
    def builder(kind, structure, current, confirmed=False, trade_date=None):
        return engine.build_plan(kind,structure,current,confirmed=confirmed,
                                 trade_date=trade_date,zone_factory=factory)
    row = engine.evaluate_candidate(c,s,day,plan_builder=builder)
    stop = row.get("setup_stop_evidence") or {}
    anchor, verification = entry.validate_assessment(review,s,row["code"],day)
    agrees = (verification=="VERIFIED" and isinstance(review,dict)
              and review.get("confirmation")=="CONFIRMED"
              and review.get("mode")==row.get("setup_type")
              and engine.pos(stop.get("anchor_price")) and engine.pos(anchor)
              and abs(stop["anchor_price"]-anchor)<=.001)
    eligible = row["status"]=="READY" and agrees
    return {"version":VERSION,"not_buy_order":True,"eligible_shadow":eligible,
            "engine_status":row["status"],"engine_reason":row.get("decision_reason"),
            "wait_reason":row.get("wait_reason"),"review_verification":verification,
            "review_agreement":agrees,**detail,
            "verified_zone":row.get("entry_zone") if eligible and not preflight else None,
            "risk_pct":row.get("initial_risk_pct") if eligible and not preflight else None,
            "reward_R":row.get("upside_to_resistance_R") if eligible and not preflight else None}


def preflight(c,s,day,review):
    """Expose actual risk constraints before model generation, not old price band."""
    return run_gate(c,s,day,review,preflight=True)


def verify(c,s,day,review,proposal,evidence_keys):
    """Validate exactly one prediction and independently recompute existing gates."""
    base = {"version":VERSION,"not_buy_order":True,"eligible_shadow":False,
            "verified_zone":None,"risk_pct":None,"reward_R":None}
    fields = {"code","as_of_date","range","price_basis","evidence_refs","rationale","uncertainty","missing"}
    if (not isinstance(proposal,dict) or set(proposal)!=fields
        or proposal["code"]!=str(c.get("code") or "").zfill(6)
        or proposal["as_of_date"]!=day or proposal["price_basis"]!="completed_daily_bar"):
        return base | {"price_check":"INVALID_MODEL_CONTRACT"}
    refs=proposal["evidence_refs"]
    if (not isinstance(refs,list) or not refs
        or any(not isinstance(x,str) or x not in evidence_keys for x in refs)
        or not entry.text_ok(proposal["rationale"]) or not entry.text_ok(proposal["uncertainty"])
        or not isinstance(proposal["missing"],list)
        or any(not isinstance(x,str) or not x for x in proposal["missing"])):
        return base | {"price_check":"INVALID_EVIDENCE_REFERENCES"}
    raw=proposal["range"]
    if raw is None:
        return base | {"price_check":"MODEL_ABSTAINED","raw_range":None}
    if not valid_range(raw):
        return base | {"price_check":"INVALID_RANGE"}
    return run_gate(c,s,day,review,raw) | {"raw_range":raw}
