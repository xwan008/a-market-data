"""Existing quote shards provide daily momentum; 65-bar OHLCV is loaded only for screened names.

Do not persist an all-market detailed price-structure JSON.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import mean, median


def load_momentum_shards(trade_date: str, shard_dir="data/shards") -> dict:
    root = Path(shard_dir)
    paths = sorted(root.glob("*.json"))
    if not paths:
        raise ValueError("momentum_shards_missing")
    companies = {}
    valid = 0
    total = 0
    for path in paths:
        shard = json.loads(path.read_text(encoding="utf-8"))
        if str(shard.get("trade_date")) != trade_date:
            raise ValueError("momentum_shard_date_mismatch:" + path.name)
        for code, stock in (shard.get("stocks") or {}).items():
            if code in companies:
                raise ValueError("momentum_duplicate_stock:" + code)
            total += 1
            trend = (stock or {}).get("trend") or {}
            memo = trend.get("momentum_evidence") or {}
            fresh = (memo.get("data_date") == trade_date
                     and trend.get("last_date") == trade_date
                     and trend.get("history_confidence") in ("high", "medium")
                     and all(isinstance(memo.get(key), (int, float))
                             for key in ("return_3d_pct", "return_5d_pct", "return_20d_pct")))
            if fresh:
                valid += 1
            companies[code] = {
                "data_status": "verified" if fresh else "unavailable",
                "data_date": memo.get("data_date"),
                "phase_evidence": {
                    "return_3d_pct": memo.get("return_3d_pct"),
                    "return_5d_pct": memo.get("return_5d_pct"),
                    "volume_ratio_1d": memo.get("volume_ratio_1d"),
                    "return_20d_pct": memo.get("return_20d_pct"),
                },
            }
    if total == 0 or valid / total < .90:
        raise ValueError(f"momentum_coverage_below_90pct:{valid}/{total}")
    return {"reference_trade_date": trade_date, "companies": companies,
            "momentum_valid": valid, "momentum_total": total}


def prescreen_price_quality(rows, trade_date):
    """Unrounded price-only component from completed bars, local to TOP5."""
    bars = rows[-15:]
    if len(bars) != 15 or bars[-1]["date"] != trade_date:
        return None
    if any(a["date"] >= b["date"] for a, b in zip(bars, bars[1:])):
        return None
    for bar in bars:
        if not all(type(bar.get(k)) in (int, float) and math.isfinite(bar[k])
                   and bar[k] > 0 for k in ("low", "high", "close")):
            return None
        if not bar["low"] <= bar["close"] <= bar["high"]:
            return None
    atr = mean(max(b["high"] - b["low"], abs(b["high"] - a["close"]),
                   abs(b["low"] - a["close"])) for a, b in zip(bars, bars[1:]))
    if atr <= 0:
        return None

    def scale(distance):
        return max(0.0, min(1.0, (1 + distance / atr) / 2))

    close = bars[-1]["close"]
    breakout = scale(close - 1.002 * max(b["high"] for b in bars[-6:-1]))
    momentum = scale(close - bars[-4]["close"])
    location = mean((b["close"] - b["low"]) / (b["high"] - b["low"])
                    if b["high"] > b["low"] else .5 for b in bars[-3:])
    return mean((breakout, momentum, location))


class SelectedStockStructures:
    """Compute 65-day technical signals for hard-filtered companies only."""

    def __init__(self, trade_date: str, shard_dir="data/shards"):
        from build_full_market_price_structure import base_metrics, classify, rows_for, transition_quality_evidence
        self._base_metrics = base_metrics
        self._classify = classify
        self._rows_for = rows_for
        self._transition_quality_evidence = transition_quality_evidence
        self.trade_date = trade_date
        snapshot = load_momentum_shards(trade_date, shard_dir)
        returns = [
            row["phase_evidence"]["return_20d_pct"]
            for row in snapshot["companies"].values()
            if row["data_status"] == "verified"
        ]
        if not returns:
            raise ValueError("market_relative_strength_baseline_missing")
        self.market_ret20 = median(returns) / 100

    @staticmethod
    def _attention_resistance(rows, current, trade_date):
        """As-of 120–180-bar confirmed swing-high for TOP5 research and risk annotation."""
        if len(rows) < 120 or rows[-1]["date"] != trade_date:
            return {"status": "UNVERIFIED", "price": None,
                    "reason": "not_enough_same_day_history"}
        pivots = []
        for i in range(3, len(rows) - 3):
            high = rows[i]["high"]
            if (high > current * 1.005
                    and all(high >= rows[k]["high"] for k in range(i - 3, i + 4))):
                pivots.append(rows[i])
        if not pivots:
            return {"status": "UNVERIFIED", "price": None,
                    "reason": "no_confirmed_overhead_pivot_in_lookback",
                    "history_points": len(rows)}
        nearest = min(pivots, key=lambda r: r["high"])
        return {"status": "VERIFIED", "price": round(nearest["high"], 4),
                "date": nearest["date"], "source": "asof_180bar_confirmed_pivot",
                "history_points": len(rows)}

    def get(self, code: str, company: dict, *, for_prescreen=False) -> dict:
        # Keep original 65-bar trading indicators; longer history is ONLY
        # for the separate attention/resistance annotation.
        full_rows = [r for r in self._rows_for(code)
                     if r["date"] <= self.trade_date][-180:]
        base = self._base_metrics(code, company.get("name") or code, full_rows[-65:],
                                  {"price": company.get("price")},
                                  self.trade_date, min_points=65)
        assessed = self._classify(base, self.market_ret20)
        if assessed.get("data_status") == "verified":
            assessed["attention_resistance"] = self._attention_resistance(
                full_rows, assessed["current_price"], self.trade_date)
            if for_prescreen:
                assessed["prescreen_price_quality"] = prescreen_price_quality(full_rows, self.trade_date)
                evidence = self._transition_quality_evidence(full_rows[-65:], assessed["trend_phase"])
                if evidence:
                    assessed["prescreen_transition_quality"] = evidence
        return assessed
