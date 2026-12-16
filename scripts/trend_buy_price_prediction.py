"""Fixed-coefficient ATR price predictor.

No trade admission, risk gate, stop or target. This is a statistical price
reference, never an order.  Inputs must be completed-day
facts in the historical feature order; no next-session observations.
"""
from __future__ import annotations
import math
from datetime import date

VERSION = "AD_MID_075_ATR_V1"
SOURCE_COMMIT = "1e30d7e3a8d5beb67650db5de18a7bdde9bdbb22"
SOURCE_MODEL_BLOB = "07236609e9388b927fd120b8087b131ddbefe0ca"
FEATURES = ["ret3","ret5","log v1","log v5","close location","D close-low / ATR","D range / ATR","D return / ATR","distance prior5 high / ATR","distance MA20 / ATR","ATR / close","higherLow","market median daily return pct","sector median daily return population std pct"]
MU = [4.87671888542524,6.2724013518356445,0.351385220568752,0.18943971125171527,0.7522079676864644,1.0190469083101974,1.2764647601885626,0.7219100128404385,0.14783741630429698,1.578340524751963,0.033570622242464807,0.7971014492753623,-0.47530434782608694,1.6197653046425458]
SD = [4.284491397776828,5.741708185170846,0.47646955931675,0.27850599472634513,0.2240576129225969,0.5981572503948464,0.5185667926626607,0.6440231440212458,0.8230397640717603,1.170664359468659,0.013255776375169477,0.40215759204381474,1.4708965057273091,0.2941678961728002]
BETA = [-0.4137532176810236,0.03524192379026807,0.021493511484450098,-0.06096918661515743,-0.07252224438880107,0.027519858918688182,0.01195762362184883,-0.01913427029700161,0.04654644544118956,0.005405156486439558,-0.0923168133478475,-0.00015586247899282565,0.004874235375885001,0.015267406079869046,0.03783149251440554]

def finite(x):
    return type(x) in (int, float) and math.isfinite(x)

def clip(x, lo, hi):
    return min(hi, max(lo, x))

def predict(code, as_of_date, close, atr, features):
    """Return one unrounded reference interval or explicit missing result.

    The caller must verify dates and sources of all fourteen input facts.
    Use fixed coefficients and retain the unrounded price interval.
    """
    if (not isinstance(code, str) or len(code) != 6 or not code.isascii()
            or not code.isdigit() or not isinstance(as_of_date, str)
            or date.fromisoformat(as_of_date).isoformat() != as_of_date):
        raise ValueError("PREDICTION_IDENTITY")
    result = {"code": code, "as_of_date": as_of_date, "method": VERSION,
              "prediction_zone": None, "not_buy_order": True}
    if not finite(close) or close <= 0 or not finite(atr) or atr <= 0:
        return dict(result, prediction_status="UNAVAILABLE", reason="INVALID_COMPLETED_PRICE_OR_ATR")
    if (not isinstance(features, (list, tuple)) or len(features) != len(FEATURES)
            or not all(finite(v) for v in features)):
        return dict(result, prediction_status="UNAVAILABLE", reason="INCOMPLETE_FEATURES")
    # Preserve the producer's left-to-right float accumulation on every Python version.
    adjustment = 0.0
    for v, m, s, b in zip(features, MU, SD, BETA[1:]):
        adjustment += b * clip((v-m)/s, -3, 3)
    center = clip(BETA[0] + adjustment, -2, .5)
    lo,hi = close+(center-.375)*atr, close+(center+.375)*atr
    if not (finite(lo) and finite(hi) and 0 < lo < hi):
        return dict(result, prediction_status="UNAVAILABLE", reason="INVALID_PRICE_INTERVAL")
    return dict(result, prediction_status="AVAILABLE", prediction_zone=[lo,hi],
                center_atr=center, width_atr=.75)


def market_features(audit, as_of_date):
    """Same-date canonical market proxy; no new source or zero imputation."""
    from statistics import pstdev
    if (not isinstance(audit, dict) or audit.get("trade_date") != as_of_date
        or audit.get("benchmark_scope") != "VALID_QUOTED_MAPPED_MAIN_BOARD_STOCKS"
        or audit.get("scan_scope") != "MAPPED_SW_LEVEL3_ONLY"):
        return None
    sectors = audit.get("sectors")
    if (not isinstance(sectors, list) or len(sectors) != audit.get("industry_count")
        or len(sectors) < 2 or not all(isinstance(s, dict) and s.get("id") for s in sectors)
        or len({s["id"] for s in sectors}) != len(sectors)):
        return None
    values = [s.get("median_1d_pct") for s in sectors]
    values = [v for v in values if finite(v)]
    median_return = audit.get("market_median_return_1d_pct")
    if not finite(median_return) or len(values) < 2:
        return None
    return [median_return, pstdev(values)]


def stock_features(bars, as_of_date, frozen_close):
    """Exact historical 12 features, with arithmetic TR14 and last 3 vs prior 3 low."""
    from statistics import mean
    if (not isinstance(bars, list) or len(bars) < 21
        or not all(isinstance(b, dict) and isinstance(b.get("date"), str) for b in bars)):
        return None
    dates = [b["date"] for b in bars]
    if dates != sorted(set(dates)) or dates[-1] != as_of_date:
        return None
    bars = bars[-21:]
    for b in bars:
        if not all(finite(b.get(k)) and b[k] > 0 for k in ("open","high","low","close","volume")):
            return None
        if not b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"]:
            return None
    day = bars[-1]
    c = day["close"]
    if not finite(frozen_close) or abs(c-frozen_close) > max(.011, c*.001):
        return None
    atr = mean(max(bars[i]["high"]-bars[i]["low"],
                   abs(bars[i]["high"]-bars[i-1]["close"]),
                   abs(bars[i]["low"]-bars[i-1]["close"])) for i in range(7,21))
    if not finite(atr) or atr <= 0:
        return None
    v20 = mean(b["volume"] for b in bars[:-1])
    v5 = mean(b["volume"] for b in bars[-5:])
    span = day["high"]-day["low"]
    features = [
        (c/bars[-4]["close"]-1)*100, (c/bars[-6]["close"]-1)*100,
        math.log(day["volume"]/v20), math.log(v5/v20),
        (c-day["low"])/span if span > 0 else .5,
        (c-day["low"])/atr, span/atr, (c-bars[-2]["close"])/atr,
        (c-max(b["high"] for b in bars[-6:-1]))/atr,
        (c-mean(b["close"] for b in bars[-20:]))/atr, atr/c,
        int(min(b["low"] for b in bars[-3:]) > min(b["low"] for b in bars[-6:-3])),
    ]
    return {"close":c, "atr":atr, "features":features}


def frozen_source_packet(root, day, companies):
    """Read existing same-day audit and OHLCV shards once per prefix.

    Only frozen TOP5 companies are materialized for subsequent locked TOP1
    inference. No online acquisition, fitting or trading qualification.
    """
    import hashlib
    import json
    from pathlib import Path
    root = Path(root)
    def read(path):
        raw = path.read_bytes()
        return json.loads(raw), hashlib.sha1(("blob %d\0" % len(raw)).encode()+raw).hexdigest()
    try:
        audit, market_sha = read(root/"data/research/sector_discovery_audit.json")
        market = market_features(audit, day)
    except (OSError, ValueError, TypeError):
        market, market_sha = None, None
    shards = {}
    out = {}
    for company in companies:
        code = company["code"]
        prefix = code[:4]
        if prefix not in shards:
            try:
                shards[prefix] = read(root/"data/history_shards"/(prefix+".json"))
            except (OSError, ValueError, TypeError):
                shards[prefix] = ({}, None)
        shard, history_sha = shards[prefix]
        item = (shard.get("stocks") or {}).get(code) or {}
        inputs = stock_features(item.get("history"), day, company.get("asof_price"))
        out[code] = {"as_of_date":day, "code":code, "market_source_blob":market_sha,
                     "history_source_blob":history_sha,
                     "close":inputs["close"] if inputs else None,
                     "atr":inputs["atr"] if inputs else None,
                     "features":inputs["features"]+market if inputs and market is not None else None}
    return out
