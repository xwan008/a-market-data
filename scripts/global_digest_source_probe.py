"""Research-only source probe. No production writes, no model calls, no schedule."""
from __future__ import annotations
import argparse
import concurrent.futures
import datetime as dt
import importlib.metadata
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

NEWSNOW = "https://newsnow.busiyi.world/api/s?id="
BLS = "https://www.bls.gov/schedule/news_release/bls.ics"
NBS = "https://www.stats.gov.cn/sj/fbrc/bnxxfb/"
LIMIT = 4 * 1024 * 1024
UTC = dt.timezone.utc

def now():
    return dt.datetime.now(UTC).isoformat()

def get(url):
    request = Request(url, headers={"User-Agent": "global-digest-research/0.1", "Accept": "*/*"})
    with urlopen(request, timeout=10) as response:
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("RESPONSE_TOO_LARGE")
        return raw, response.headers.get_content_type()

def parse_hotlist(raw, expected):
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("id") != expected:
        raise ValueError("HOTLIST_ID_MISMATCH")
    if payload.get("status") not in ("success", "cache"):
        raise ValueError("HOTLIST_STATUS_INVALID")
    rows = payload.get("items")
    if not isinstance(rows, list) or not rows:
        raise ValueError("HOTLIST_EMPTY_OR_INVALID")
    good = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, url = row.get("title"), row.get("url")
        if isinstance(title, str) and title.strip() and isinstance(url, str):
            u = urlsplit(url)
            if u.scheme in ("http", "https") and u.netloc:
                good.append({"title": title[:250], "url": url, "provider_id": row.get("id")})
    if not good:
        raise ValueError("HOTLIST_NO_VALID_ITEMS")
    # Cache update is not article publication time. Historical replay needs an
    # archived snapshot, not a fresh request made after the requested cutoff.
    return {"valid_items": len(good), "total_items": len(rows),
            "provider_updated_at_raw": payload.get("updatedTime"),
            "provider_status": payload.get("status"), "sample": good[:3],
            "temporal_eligibility": "UNVERIFIED"}

def parse_ics(raw):
    lines = raw.decode("utf-8-sig").splitlines()
    if not lines or lines[0].strip() != "BEGIN:VCALENDAR" or "END:VCALENDAR" not in lines:
        raise ValueError("INVALID_ICAL")
    unfolded = []
    for line in lines:
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    events, current = [], None
    for line in unfolded:
        if line == "BEGIN:VEVENT":
            if current is not None:
                raise ValueError("NESTED_EVENT")
            current = {}
        elif line == "END:VEVENT":
            if current is None or not current.get("DTSTART") or not current.get("SUMMARY"):
                raise ValueError("INVALID_EVENT")
            events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            name = key.split(";", 1)[0]
            if name in ("DTSTART", "SUMMARY", "UID", "STATUS", "RRULE"):
                current[name] = value
                if name == "DTSTART":
                    current["DTSTART_PARAMS"] = key
    if not events or current is not None:
        raise ValueError("NO_COMPLETE_EVENTS")
    # Discovery only: recurrence, cancellations, timezone normalization,
    # calendar vintage and next-seven-day coverage are not yet certified.
    return {"events": len(events), "sample": events[:3],
            "temporal_eligibility": "UNVERIFIED"}

def hot(source):
    raw, kind = get(NEWSNOW + source)
    if kind != "application/json":
        raise ValueError("EXPECTED_JSON")
    return parse_hotlist(raw, source)

def bls():
    raw, _ = get(BLS)
    return parse_ics(raw)

def nbs():
    raw, kind = get(NBS)
    if kind != "text/html" or "发布日程" not in raw.decode("utf-8", errors="replace"):
        raise ValueError("NBS_EXPECTED_PAGE_NOT_FOUND")
    return {"bytes": len(raw), "page_marker": "发布日程", "scope": "DISCOVERY_ONLY"}

def ak_worker(name):
    import akshare as ak
    from zoneinfo import ZoneInfo
    start = (dt.datetime.now(ZoneInfo("Asia/Shanghai")).date() - dt.timedelta(days=14)).strftime("%Y%m%d")
    if name.startswith("cn_"):
        df = ak.index_zh_hist_em(symbol=name[3:], period="daily", start_date=start)
    elif name == "global_index_catalog":
        df = ak.index_global_spot_em()
    elif name == "global_futures_catalog":
        df = ak.futures_global_spot_em()
    elif name == "global_copper_history":
        df = ak.futures_global_hist_em(symbol="HG00Y")
    else:
        raise ValueError("UNKNOWN_PROBE")
    if df is None or df.empty:
        raise ValueError("EMPTY_TABLE")
    print(json.dumps({"akshare_version": importlib.metadata.version("akshare"),
        "rows": len(df), "columns": [str(x) for x in df.columns],
        "sample": json.loads((df.tail(3) if "catalog" not in name else df.head(100)).to_json(orient="records", force_ascii=False, date_format="iso")),
        "scope": "DISCOVERY_ONLY", "temporal_eligibility": "UNVERIFIED"}, ensure_ascii=False, allow_nan=False))

def ak_probe(name):
    # Separate process gives a hard timeout even when an SDK lacks timeout args.
    proc = subprocess.run([sys.executable, __file__, "--ak-worker", name],
                          capture_output=True, text=True, timeout=35)
    if proc.returncode:
        raise ValueError("AKSHARE_CALL_FAILED")
    return json.loads(proc.stdout.strip().splitlines()[-1])

def run_one(name, fn, source):
    started = now()
    t = time.monotonic()
    errors = []
    for attempt in range(1, 3):
        try:
            data = fn()
            return {"name": name, "source": source, "status": "PROBE_OK",
                    "attempts": attempt, "prior_errors": errors, "started_at": started,
                    "finished_at": now(), "elapsed_s": round(time.monotonic()-t, 3), "data": data}
        except Exception as exc:
            # Keep diagnostics bounded; do not store full HTTP response bodies.
            errors.append(type(exc).__name__ + (":" + str(exc)[:90] if isinstance(exc, ValueError) else ""))
            if attempt == 1:
                time.sleep(1)
    return {"name": name, "source": source, "status": "PROBE_FAILED", "attempts": 2,
            "errors": errors, "started_at": started, "finished_at": now(),
            "elapsed_s": round(time.monotonic()-t, 3)}

def self_test():
    def must_reject(fn):
        try:
            fn()
        except (ValueError, TypeError):
            return
        raise AssertionError("expected rejection")
    hot_ok = {"id": "zhihu", "status": "success", "updatedTime": 1,
              "items": [{"title": "fixture", "url": "https://example.org/a", "id": 1}]}
    assert parse_hotlist(json.dumps(hot_ok).encode(), "zhihu")["valid_items"] == 1
    must_reject(lambda: parse_hotlist(b"<html>blocked</html>", "zhihu"))
    must_reject(lambda: parse_hotlist(json.dumps(hot_ok).encode(), "weibo"))
    must_reject(lambda: parse_hotlist(json.dumps({**hot_ok, "items": []}).encode(), "zhihu"))
    must_reject(lambda: parse_hotlist(json.dumps({**hot_ok, "status": "error"}).encode(), "zhihu"))
    must_reject(lambda: parse_hotlist(json.dumps({**hot_ok, "items": [{"title": "x", "url": "javascript:x"}]}).encode(), "zhihu"))
    ics = b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;TZID=America/New_York:20261210T083000\r\nSUMMARY:Example\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    assert parse_ics(ics)["sample"][0]["DTSTART_PARAMS"] == "DTSTART;TZID=America/New_York"
    must_reject(lambda: parse_ics(b"<html>denied</html>"))
    must_reject(lambda: parse_ics(b"BEGIN:VCALENDAR\nEND:VCALENDAR"))
    must_reject(lambda: parse_ics(ics.replace(b"SUMMARY:Example\r\n", b"")))
    print("10 offline assertions passed; no live-source or production claim")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--ak-worker")
    p.add_argument("--output", type=Path, default=Path("global_digest_probe.json"))
    a = p.parse_args()
    if a.self_test:
        self_test()
        return
    if a.ak_worker:
        ak_worker(a.ak_worker)
        return
    started = now()
    jobs = [(s, lambda s=s: hot(s), NEWSNOW+s) for s in ("zhihu", "weibo")]
    jobs += [("bls_ics", bls, BLS), ("nbs_calendar_page", nbs, NBS)]
    jobs += [(n, lambda n=n: ak_probe(n), "AKShare / Eastmoney") for n in
             ("cn_000001", "cn_399001", "cn_399006", "cn_000688", "global_index_catalog",
              "global_futures_catalog", "global_copper_history")]
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(run_one, *job) for job in jobs]
        results = [f.result() for f in futures]
    report = {"schema_version": 1, "mode": "RESEARCH_ONLY",
              "production_ready": False, "started_at": started, "finished_at": now(),
              "results": results, "probe_ok": sum(r["status"]=="PROBE_OK" for r in results),
              "probe_total": len(results)}
    a.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "results"}))

if __name__ == "__main__":
    main()
