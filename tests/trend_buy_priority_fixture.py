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


# Independently scored from the 2026-12-11 bars. Only these three orders
# change. The remaining industries and all candidate identities stay pinned.
CONTINUOUS_ORDER = {
    "S370403": ["603233", "603939", "603883", "002727"],
    "S461002": ["600706", "600138", "600593"],
    "S461003": ["000430", "002159", "600749", "603099", "000888"],
}


def apply_continuous_order(groups, field="candidate_codes"):
    """Rebind only ordered code lists on detached copies of the frozen fixture."""
    by_industry = {group["industry_code"]: group for group in groups}
    assert len(by_industry) == len(groups)
    for industry, codes in CONTINUOUS_ORDER.items():
        group = by_industry[industry]
        assert sorted(group[field]) == sorted(codes)
        group[field] = list(codes)
