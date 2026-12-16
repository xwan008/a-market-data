"""Synthetic reverse order to expose any leakage into the industry/monitoring order."""


def add_priority(evidence):
    selection = evidence["top1_selection"]
    codes = [p["top1_code"] for p in selection["items"] if p["top1_code"] is not None]
    if len(codes) >= 2:
        evidence["priority_assessment"] = {
            "trade_date": selection["trade_date"], "source_blob": selection["source_blob"],
            "items": [{"code": code, "tier": tier, "watch_only": False,
                       "sector": "synthetic", "structure": "synthetic", "funds": "synthetic",
                       "reason": "synthetic", "risk": "synthetic", "condition": "synthetic"}
                      for tier, code in enumerate(reversed(codes), 1)]}
