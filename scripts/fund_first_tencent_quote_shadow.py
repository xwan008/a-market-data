"""Shadow-only Tencent unadjusted quotation replacement, with independent controls."""
import argparse
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
import json
import re
import time
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode
from unittest.mock import patch

import freeze_trend_buy_fund_flow as flow
import fund_first_top5_shadow as shadow

TX = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
EM = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
PREVIOUS_TIMEOUTS = {"002134", "002579", "002938", "600601", "603920", "600522"}


def tencent_url(code, dates):
    start = (date.fromisoformat(dates[0])-timedelta(days=7)).isoformat()
    end = (date.fromisoformat(dates[-1])+timedelta(days=1)).isoformat()
    return TX + "?" + urlencode({"_var": "kline_day",
            "param": f"{flow.symbol(code)},day,{start},{end},64,",
            "r": "0.8205512681390605"})


def parse_tencent(raw, code, dates):
    text = raw.strip()
    # Only accept JSON or the known JavaScript assignment wrapper; never eval.
    if not text.startswith("{"):
        match = re.fullmatch(r"(?:var\s+)?kline_day\s*=\s*(\{.*\})\s*;?", text, re.S)
        flow.require(match is not None, "TX_KLINE_WRAPPER")
        text = match.group(1)
    obj = json.loads(text)
    flow.require(obj.get("code") == 0, "TX_KLINE_RESPONSE")
    data = (obj.get("data") or {}).get(flow.symbol(code))
    flow.require(isinstance(data, dict) and isinstance(data.get("day"), list),
                 "TX_KLINE_SECURITY_OR_UNADJUSTED_MISSING")
    rows = data["day"]
    days = [r[0] for r in rows]
    flow.require(days == sorted(set(days)), "TX_KLINE_DUPLICATE_OR_UNSORTED")
    missing = sorted(set(dates)-set(days))
    flow.require(not missing, "TX_KLINE_SESSION_COVERAGE:missing="+str(missing)
                 +";received="+str(days))
    # Tencent can return a wider window; only frozen requested sessions enter calculations.
    output = {}
    for r in rows:
        if r[0] not in dates:
            continue
        flow.require(len(r) >= 9, "TX_KLINE_SCHEMA")
        o, c, h, l, lots = map(flow.numeric, r[1:6])
        amount = flow.numeric(r[8]) * 10000
        flow.require(0 < l <= min(o, c) <= max(o, c) <= h and lots > 0 and amount > 0,
                     "TX_KLINE_VALUE")
        # Main-board stock volume is in lots of 100 shares. VWAP must be
        # between the daily low/high, allowing only minor rounding.
        vwap = amount / (lots * 100)
        flow.require(l * .995 <= vwap <= h * 1.005, "TX_KLINE_AMOUNT_UNIT_OR_RANGE")
        output[r[0]] = {"close": c, "amount": amount}
    return output


def eastmoney_quotes(code, dates):
    secid = ("1." if flow.symbol(code).startswith("sh") else "0.") + code
    url = EM + "?" + urlencode({"secid": secid, "fields1": "f1,f2,f3",
            "fields2": "f51,f52,f53,f54,f55,f56,f57", "klt": 101, "fqt": 0,
            "beg": dates[0].replace("-", ""), "end": dates[-1].replace("-", ""),
            "lmt": 64, "ut": "fa5fd1943c7b386f172d6893dbfba10b"})
    obj = json.loads(flow.get(url, "https://quote.eastmoney.com/"))
    data = obj.get("data") or {}
    flow.require(obj.get("rc") == 0 and data.get("code") == code
                 and data.get("market") == int(secid[0]), "EM_KLINE_IDENTITY")
    rows = [r.split(",") for r in data.get("klines", [])]
    days = [r[0] for r in rows]
    flow.require(days == sorted(set(days)) and set(days) == set(dates), "EM_KLINE_COVERAGE")
    result = {}
    for r in rows:
        close, amount = flow.numeric(r[2]), flow.numeric(r[6])
        flow.require(close > 0 and amount > 0, "EM_KLINE_VALUE")
        result[r[0]] = {"close": close, "amount": amount}
    return result


def compare_rows(tx, control):
    days = sorted(set(tx) & set(control))
    if not days:
        return {"status": "UNKNOWN", "days": 0}
    amount_gap = max(abs(tx[d]["amount"] / control[d]["amount"] - 1) for d in days)
    close_gaps = [abs(tx[d]["close"]-control[d]["close"]) for d in days if "close" in control[d]]
    close_gap = max(close_gaps) if close_gaps else None
    status = "VERIFIED" if amount_gap <= .001 and (close_gap is None or close_gap < .005) else "MISMATCH"
    return {"status": status, "days": len(days), "max_amount_gap_pct": 100*amount_gap,
            "max_close_gap": close_gap}


def run(root):
    old = flow.read(root/"research/trend_buy_candidates/latest.json")
    flow.validate_frozen(root, old)
    # Existing frozen production amount was independently queried from Sina.
    controls = {c:{r["date"]:{"amount": r["amount_cny"]} for r in s["daily"]}
                for g in old["fund_flow"]["groups"] if g["status"]=="VERIFIED"
                for c,s in g["stocks"].items()}
    captured, diagnostics = {}, {}
    lock = Lock()
    original_collect = flow.collect_stock

    def quote(code, dates):
        tick = time.monotonic()
        url = tencent_url(code, dates)
        try:
            rows = parse_tencent(flow.get(url, "https://gu.qq.com/"), code, dates)
            # Where existing independent evidence exists, fail closed on mismatch.
            cross = compare_rows(rows, controls.get(code, {}))
            with lock:
                captured[code] = rows
                diagnostics[code] = {"status":"VERIFIED", "days":len(rows), "url":url,
                                     "seconds":round(time.monotonic()-tick,3),
                                     "sina_frozen_control":cross}
            flow.require(cross["status"] != "MISMATCH", "TX_SINA_AMOUNT_CONFLICT")
            return rows
        except Exception as exc:
            with lock:
                diagnostics.setdefault(code, {"url":url})
                diagnostics[code].update(status="FAILED", error=str(exc)[:500],
                                         seconds=round(time.monotonic()-tick,3))
            raise

    def collect(code, dates, frozen, provider, quotes):
        s = original_collect(code, dates, frozen, provider, quotes)
        # Original collector's static Sina source label is not valid for this run.
        s["sources"] = [u for u in s["sources"] if not u.startswith(flow.SINA_QUOTE)]
        s["sources"].append(tencent_url(code, dates))
        s["turnover_amount_source"] = "tencent_newfqkline_unadjusted_cny; closing_quote_crosscheck_when_applicable"
        return s

    with patch.object(flow, "actual_quotes", quote), patch.object(flow, "collect_stock", collect):
        report = shadow.run(root)
    # Target the exact six prior failures with a separate, unadjusted source.
    # This control is diagnostic, not a fallback that masks Tencent failure.
    def independent(code):
        if code not in captured:
            return code, {"status":"UNKNOWN", "reason":"TX_NOT_AVAILABLE"}
        try:
            other = eastmoney_quotes(code, sorted(captured[code]))
            return code, compare_rows(captured[code], other)
        except Exception as exc:
            return code, {"status":"UNKNOWN","reason":str(exc)[:500]}

    tick = time.monotonic()
    with ThreadPoolExecutor(max_workers=3) as ex:
        extra = dict(ex.map(independent, sorted(PREVIOUS_TIMEOUTS)))
    report["quotation_test"] = {"provider":"tencent_direct_no_sina_fallback",
        "direct_success":sum(d["status"]=="VERIFIED" for d in diagnostics.values()),
        "direct_attempted":len(diagnostics), "stocks":diagnostics,
        "previous_timeouts":{c:diagnostics.get(c,{"status":"UNKNOWN"}) for c in sorted(PREVIOUS_TIMEOUTS)},
        "eastmoney_independent_controls":extra, "control_seconds":round(time.monotonic()-tick,3)}
    print("TX_QUOTE_RESULT", json.dumps(report["quotation_test"], ensure_ascii=False), flush=True)
    return report


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    path=a.output.resolve()
    if shadow.ROOT==path or shadow.ROOT in path.parents:
        raise ValueError("SHADOW_OUTPUT_MUST_BE_OUTSIDE_REPO")
    report=run(shadow.ROOT)
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    if json.loads(path.read_text()) != report:
        raise ValueError("SHADOW_READBACK_MISMATCH")
    q=report["quotation_test"]
    controls=q["eastmoney_independent_controls"]
    all_independent=all(controls[c]["status"]=="VERIFIED" or
        (controls[c]["status"]=="UNKNOWN" and
         q["stocks"].get(c,{}).get("sina_frozen_control",{}).get("status")=="VERIFIED")
        for c in PREVIOUS_TIMEOUTS)
    passed=(q["direct_attempted"]==report["eligible_count"]==q["direct_success"]
            and all_independent
            and all(g["status"]=="VERIFIED" and g["comparison"]["status"]=="OBSERVATION_ONLY"
                    for g in report["groups"]))
    return 0 if passed else 2


if __name__=="__main__":
    raise SystemExit(main())
