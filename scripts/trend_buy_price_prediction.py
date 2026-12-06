"""Frozen ADmid75 price-only predictor, from PR #151 archived research.

No trade admission, risk gate, stop, target, or READY/WAIT.  This is an
experimental price reference, never an order.  Inputs must be completed-day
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
    Frozen coefficients and raw unrounded band reproduce old69 ADmid75.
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
    center = clip(BETA[0] + sum(b * clip((v-m)/s, -3, 3)
                    for v,m,s,b in zip(features, MU, SD, BETA[1:])), -2, .5)
    lo,hi = close+(center-.375)*atr, close+(center+.375)*atr
    if not (finite(lo) and finite(hi) and 0 < lo < hi):
        return dict(result, prediction_status="UNAVAILABLE", reason="INVALID_PRICE_INTERVAL")
    return dict(result, prediction_status="AVAILABLE", prediction_zone=[lo,hi],
                center_atr=center, width_atr=.75)
