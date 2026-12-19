"""Verified completed-session fund history for the initial assessment."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode

import freeze_trend_buy_fund_flow as frozen
import intraday_market_sources as probe

def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def blob_sha(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def session_dates(sessions, expected):
    day = dt.date.fromisoformat(expected)
    if day not in sessions:
        raise ValueError("HISTORY_BASELINE_NOT_SESSION")
    index = sessions.index(day)
    return [d.isoformat() for d in sessions[max(0, index-19):index+1]]


def checked_history(row, sym, dates, kind):
    """Require a contiguous completed-session suffix, not a fabricated 20-day window."""
    if not dates or row.get("code") != sym[2:] or row.get("trade_date") != dates[-1]:
        raise ValueError("HISTORY_IDENTITY_DATE")
    provider = row.get("provider")
    if provider not in frozen.PROVIDERS:
        raise ValueError("HISTORY_PROVIDER")
    raw = row.get("daily")
    if not isinstance(raw, list) or not 5 <= len(raw) <= len(dates):
        raise ValueError("HISTORY_COVERAGE")
    if [r.get("date") for r in raw] != dates[-len(raw):]:
        raise ValueError("HISTORY_NOT_CONTIGUOUS")
    rows = []
    for r in raw:
        net = frozen.numeric(r["main_net_cny"])
        amount = frozen.numeric(r["amount_cny"])
        if amount <= 0 or abs(net) > amount:
            raise ValueError("HISTORY_AMOUNT")
        clean = {"date": r["date"], "main_net_cny": net, "amount_cny": amount}
        if "big_net_cny" in r and "super_net_cny" in r:
            big, sup = frozen.numeric(r["big_net_cny"]), frozen.numeric(r["super_net_cny"])
            if abs(big + sup - net) > 2 or max(abs(big), abs(sup)) > amount:
                raise ValueError("HISTORY_CLASSIFICATION")
            clean.update(big_net_cny=big, super_net_cny=sup)
        rows.append(clean)
    return {"code": sym[2:], "provider": provider, "definition": frozen.DEFINITIONS[provider],
            "trade_date": dates[-1], "source_kind": kind, "queried_at": row.get("queried_at"),
            "coverage": "COMPLETE" if len(rows) == 20 else "PARTIAL",
            "daily": rows, "windows": frozen.metrics(rows),
            "sources": row.get("sources", []), "unit": "CNY"}


def frozen_histories(root, expected, symbols, dates, formal_run_id):
    """Read only the admission blob actually named by the paired formal result."""
    if not formal_run_id:
        return {}
    try:
        formal = load(root / "research/trend_buy_formal_result.json")
        raw = (root / "research/trend_buy_candidates/latest.json").read_bytes()
        provenance = formal.get("fresh_mainline_provenance") or {}
        if (formal.get("trade_date") != expected or formal.get("run_id") != formal_run_id
                or provenance.get("company_research_admission_sha") != blob_sha(raw)):
            return {}
        admission = json.loads(raw)
        flow = admission.get("fund_flow") or {}
        if admission.get("trade_date") != expected or flow.get("trade_date") != expected:
            return {}
    except (OSError, ValueError, TypeError, KeyError):
        return {}
    matches = {}
    ambiguous = set()
    targets = set(symbols)
    for group in flow.get("groups", []):
        if group.get("status") != "VERIFIED":
            continue
        for code, row in (group.get("stocks") or {}).items():
            sym = ("sh" if code.startswith("6") else "sz") + code
            if sym not in targets or row.get("provider") != group.get("provider"):
                continue
            try:
                data = checked_history(row, sym, dates, "FORMAL_FROZEN_ADMISSION")
                data["admission_blob_sha"] = blob_sha(raw)
            except (ValueError, TypeError, KeyError):
                continue
            if sym in matches and (matches[sym]["provider"] != data["provider"] or
                                   matches[sym]["daily"] != data["daily"]):
                ambiguous.add(sym)
            else:
                matches[sym] = data
    return {k: v for k, v in matches.items() if k not in ambiguous}


def fetch_completed_history(sym, dates):
    """Reuse upstream exact unadjusted quote and amount checks, without its close-only Tencent gate."""
    code = sym[2:]
    quotes = frozen.actual_quotes(code, dates)
    if dates[-1] not in quotes:
        raise ValueError("HISTORY_LAST_CLOSE_MISSING")
    params = {"secid": ("1." if sym.startswith("sh") else "0.") + code,
              "fields1": "f1,f2,f3,f7", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63",
              "klt": 101, "lmt": 21, "end": dates[-1].replace("-", ""),
              "ut": "b2884a393a59ad64002292a3e90d46a5"}
    url = frozen.EM + "?" + urlencode(params)
    txt, received = probe.get(url, referer="https://data.eastmoney.com/")
    body = json.loads(txt)
    data = body.get("data") or {}
    if body.get("rc") != 0 or str(data.get("code")) != code or data.get("market") != int(params["secid"][0]):
        raise ValueError("HISTORY_SECURITY_MISMATCH")
    raw = [s.split(",") for s in data.get("klines", [])]
    all_dates = [r[0] for r in raw]
    if all_dates != sorted(set(all_dates)) or any(d > received.date().isoformat() for d in all_dates):
        raise ValueError("HISTORY_DATE_ORDER")
    # A provider may include today's incomplete bar. Never use it in completed history.
    mapping = {}
    for r in raw:
        day = r[0]
        if day not in dates or day not in quotes:
            continue
        if len(r) != 13:
            raise ValueError("HISTORY_COLUMNS")
        net, small, mid, big, xl, pct, sp, mp, bp, xp, close, change = map(frozen.numeric, r[1:])
        amount = quotes[day]["amount"]
        if not (amount > 0 and abs(net-big-xl) <= 1 and
                abs(net+small+mid) <= max(64, amount*1e-7) and
                abs(pct-net/amount*100) <= .0051 and abs(close-quotes[day]["close"]) < .005):
            continue
        mapping[day] = {"date": day, "main_net_cny": net, "amount_cny": amount,
                        "big_net_cny": big, "super_net_cny": xl}
    rows = []
    for day in reversed(dates):
        if day not in mapping:
            break
        rows.insert(0, mapping[day])
    return checked_history({"code": code, "provider": "eastmoney", "trade_date": dates[-1],
                            "queried_at": received.isoformat(), "daily": rows,
                            "sources": [url]}, sym, dates, "COMPLETED_SESSION_FETCH")


def resolve_history(sym, dates, frozen_rows):
    """Use one source, preferring complete coverage and then the longest series."""
    existing = frozen_rows.get(sym)
    if existing and existing["coverage"] == "COMPLETE":
        return existing
    try:
        fetched = fetch_completed_history(sym, dates)
    except Exception:
        if not existing:
            raise ValueError("HISTORY_SOURCE_UNAVAILABLE") from None
        return existing
    if existing and len(existing["daily"]) >= len(fetched["daily"]):
        return existing
    return fetched
