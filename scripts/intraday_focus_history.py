"""Completed-session funds and cross-day public observations for the formal intraday research.
No portfolio metadata, model calls, trades or upstream writes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from urllib.parse import urlencode

import freeze_trend_buy_fund_flow as frozen
import intraday_market_sources as probe

FOCUS_SCHEMA_VERSION = 3
FOCUS_RESULT_KIND = "a_share_intraday_focus"
FOCUS_MODE = "FORMAL"
FOCUS_COMPLETE_STATUS = "CORE_AND_CONTEXT_AVAILABLE"

WINDOWS = (1, 5, 10, 20)
ARCHIVE_LIMIT = 30
RESEARCH_LIMIT = 10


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
            "sources": row.get("sources", []), "unit": "CNY",
            **({"quote_source": "tencent_newkline", "amount_resolution_cny": 100}
               if row.get("quote_source") == "tencent_newkline" else {})}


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


def _source_error(exc):
    """Only known diagnostics may leave the collector. Never serialize responses or subprocess output."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return "QUOTE_TIMEOUT"
    if isinstance(exc, subprocess.CalledProcessError):
        return "QUOTE_FETCH_FAILED"
    if isinstance(exc, json.JSONDecodeError):
        return "INVALID_JSON"
    if isinstance(exc, ValueError):
        if re.fullmatch(r"HISTORY_[A-Z_]+|NONFINITE_NUMERIC|INVALID_NUMERIC|QUOTE_DUPLICATE_SESSIONS", str(exc)):
            return str(exc)
        return "INVALID_VALUE"
    if isinstance(exc, RuntimeError) and str(exc).startswith("HTTP_FAILED:"):
        attempt = r"(?:HTTPError:[0-9]{3}|URLError|TimeoutError|RemoteDisconnected|ConnectionResetError)"
        return str(exc) if re.fullmatch(rf"HTTP_FAILED:{attempt}(,{attempt})?", str(exc)) else "HTTP_FAILED"
    return type(exc).__name__


def _history_response(url, referer, status_key):
    text, received = probe.get(url, referer=referer)
    body = json.loads(text)
    if not isinstance(body, dict) or body.get(status_key) != 0 or not isinstance(body.get("data"), dict):
        raise ValueError("HISTORY_RESPONSE_INVALID")
    return body["data"], received


def _tencent_history(sym):
    # historyFundFlow alone only returns an industry insCode. Bind the history to
    # the stock in this same response. Never use today's flow as a completed day.
    url = frozen.QQ + "?" + urlencode({"code": sym, "type": "todayFundFlow,historyFundFlow",
                                       "klineNeedDay": 21}, safe=",")
    data, received = _history_response(url, "https://gu.qq.com/", "code")
    identity = data.get("todayFundFlow")
    history = data.get("historyFundFlow")
    if not isinstance(identity, dict) or identity.get("stockCode") != sym:
        raise ValueError("HISTORY_SECURITY_MISMATCH")
    desc = identity.get("desc") or ""
    if not isinstance(desc, str) or not all(term in desc for term in ("主力=超大单+大单", "20万元", "6万股")):
        raise ValueError("HISTORY_DEFINITION_CHANGED")
    if not isinstance(history, dict) or not isinstance(history.get("oneDayKlineList"), list):
        raise ValueError("HISTORY_ROWS_INVALID")
    if history.get("stockCode", sym) != sym:
        raise ValueError("HISTORY_SECURITY_MISMATCH")
    rows = history["oneDayKlineList"]
    if any(not isinstance(r, dict) or "date" not in r for r in rows):
        raise ValueError("HISTORY_ROWS_INVALID")
    return [(r["date"], r) for r in rows], received, url


def _eastmoney_history(sym, dates, quotes):
    code = sym[2:]
    params = {"secid": ("1." if sym.startswith("sh") else "0.") + code,
              "fields1": "f1,f2,f3,f7", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63",
              "klt": 101, "lmt": 21, "end": dates[-1].replace("-", ""),
              "ut": "b2884a393a59ad64002292a3e90d46a5"}
    url = frozen.EM + "?" + urlencode(params)
    data, received = _history_response(url, "https://data.eastmoney.com/", "rc")
    if str(data.get("code")) != code or data.get("market") != int(params["secid"][0]):
        raise ValueError("HISTORY_SECURITY_MISMATCH")
    if not isinstance(data.get("klines"), list) or any(not isinstance(s, str) for s in data["klines"]):
        raise ValueError("HISTORY_ROWS_INVALID")
    # Keep the original full-window format check even if a later gap limits coverage.
    rows = []
    for line in data["klines"]:
        day, *values = line.split(",")
        if day in dates and day in quotes:
            if len(values) != 12:
                raise ValueError("HISTORY_COLUMNS")
            values = list(map(frozen.numeric, values))
        rows.append((day, values))
    return rows, received, url


def _completed_row(provider, raw, day, quote):
    amount = quote["amount"]
    if provider == "tencent":
        if "price" not in raw or "mainNetIn" not in raw:
            raise ValueError("HISTORY_COLUMNS")
        close, net = frozen.numeric(raw["price"]), frozen.numeric(raw["mainNetIn"])
        detail = {}
    else:
        net, small, mid, big, xl, pct, sp, mp, bp, xp, close, change = raw
        if abs(net-big-xl) > 1 or abs(net+small+mid) > max(64, amount*1e-7):
            raise ValueError("HISTORY_CLASSIFICATION")
        if abs(pct-net/amount*100) > .0051:
            raise ValueError("HISTORY_NET_RATIO")
        detail = {"big_net_cny": big, "super_net_cny": xl}
    if close <= 0 or abs(close-quote["close"]) >= .005:
        raise ValueError("HISTORY_CLOSE_MISMATCH")
    return {"date": day, "main_net_cny": net, "amount_cny": amount, **detail}


def _tencent_quotes(sym, dates):
    """Unadjusted day (not qfqday). Completed amounts are in 0.01 万元."""
    url = "https://web.ifzq.gtimg.cn/appstock/app/newkline/newkline?param="+sym+",day,,,40,"
    data, received = _history_response(url, "https://gu.qq.com/", "code")
    block = data.get(sym) or {}
    ident = (block.get("qt") or {}).get(sym) or []
    if len(ident) < 3 or ident[2] != sym[2:] or not isinstance(block.get("day"), list):
        raise ValueError("HISTORY_SECURITY_MISMATCH")
    days = [r[0] for r in block["day"]]
    if days != sorted(set(days)) or dates[-1] >= received.date().isoformat():
        raise ValueError("HISTORY_DATE_ORDER")
    quotes = {}
    for r in block["day"]:
        day = r[0]
        if day not in dates:
            continue
        if len(r) < 9 or not re.fullmatch(r"[0-9]+\.[0-9]{2}", str(r[8])):
            raise ValueError("HISTORY_COLUMNS")
        close, high, low, lots = map(frozen.numeric, r[2:6])
        amount = int(r[8].replace(".", ""))*100
        if (not 0 < low <= close <= high or lots <= 0 or amount <= 0 or
                not (lots-1)*100*low-50 <= amount <= (lots+1)*100*high+50):
            raise ValueError("HISTORY_AMOUNT")
        quotes[day] = {"close": close, "amount": amount}
    return quotes, url


def _quote_baseline(sym, dates, errors):
    for source in ("sina", "tencent_newkline"):
        try:
            if source == "sina":
                quotes, url = frozen.actual_quotes(sym[2:], dates), None
            else:
                quotes, url = _tencent_quotes(sym, dates)
            if dates[-1] not in quotes:
                raise ValueError("HISTORY_LAST_CLOSE_MISSING")
            usable = []
            for day in reversed(dates):
                if day not in quotes or min(quotes[day]["close"], quotes[day]["amount"]) <= 0:
                    errors[source] = "HISTORY_QUOTE_COVERAGE"
                    break
                usable.append(day)
            if len(usable) >= 5:
                return quotes, usable, url
            raise ValueError("HISTORY_QUOTE_COVERAGE")
        except Exception as exc:
            errors[source] = _source_error(exc)
    raise ValueError("HISTORY_SOURCE_UNAVAILABLE")


def fetch_completed_history(sym, dates, source_errors=None):
    """Use one quote baseline and choose one continuous, completed provider series."""
    errors = source_errors if source_errors is not None else {}
    quotes, usable, quote_url = _quote_baseline(sym, dates, errors)

    candidates = []
    for provider in ("tencent", "eastmoney"):
        try:
            if provider == "tencent":
                raw, received, url = _tencent_history(sym)
            else:
                raw, received, url = _eastmoney_history(sym, dates, quotes)
            days = [day for day, _ in raw]
            if days != sorted(set(days)) or any(day > received.date().isoformat() for day in days):
                raise ValueError("HISTORY_DATE_ORDER")
            mapping = dict(raw)
            rows = []
            # Work back from the last completed session, ignoring an unfinished bar.
            for day in usable:
                if day not in mapping:
                    errors[provider] = "HISTORY_DATE_GAP"
                    break
                try:
                    rows.append(_completed_row(provider, mapping[day], day, quotes[day]))
                except ValueError as exc:
                    errors[provider] = _source_error(exc)
                    break
            if len(rows) < 5:
                continue
            result = checked_history({"code": sym[2:], "provider": provider, "trade_date": dates[-1],
                                      "queried_at": received.isoformat(), "daily": rows[::-1],
                                      "quote_source": "tencent_newkline" if quote_url else "sina",
                                      "sources": [url, quote_url] if quote_url else [url]},
                                     sym, dates, "COMPLETED_SESSION_FETCH")
            candidates.append(result)
            if len(rows) == len(usable):
                break
        except Exception as exc:
            errors[provider] = _source_error(exc)
    if not candidates:
        raise ValueError("HISTORY_SOURCE_UNAVAILABLE")
    return max(candidates, key=lambda row: len(row["daily"]))


def previous_snapshot(root, today=None):
    """Read prior formally published context; reject non-formal envelopes."""
    try:
        row = load(root / "research/intraday_focus_snapshot.json")
        day = dt.date.fromisoformat(row["trade_date"])
        formal = (row.get("schema_version") == FOCUS_SCHEMA_VERSION
                  and row.get("result_kind") == FOCUS_RESULT_KIND
                  and row.get("mode") == FOCUS_MODE
                  and row.get("research_only") is True)
        if (not formal or (today is not None and day.isoformat() > today)
                or not row.get("run_id") or not isinstance(row.get("stocks"), dict)):
            return {}
        slot = dt.datetime.fromisoformat(row["slot"])
        started = dt.datetime.fromisoformat(row["started_at"])
        finished = dt.datetime.fromisoformat(row["finished_at"])
        if (slot.date() != day or slot.strftime("%H:%M") not in probe.SLOTS
                or not 0 <= (started-slot).total_seconds() <= 150
                or not 0 <= (finished-started).total_seconds() <= 240):
            return {}
        return row
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def cached_history(previous, sym, dates, today):
    # Cache only an earlier published result of the same session, not yesterday's stale window.
    if previous.get("trade_date") != today or previous.get("expected_baseline_date") != dates[-1]:
        return None
    try:
        row = previous["stocks"][sym]["historical_fund_flow"]["data"]
        # A frozen admission must be rechecked against the current formal pair instead.
        if row.get("source_kind") != "COMPLETED_SESSION_FETCH":
            return None
        return checked_history(row, sym, dates, "COMPLETED_SESSION_FETCH")
    except (ValueError, TypeError, KeyError):
        return None


def resolve_history(sym, dates, today, frozen_rows, previous, source_errors=None):
    existing = frozen_rows.get(sym)
    cached = cached_history(previous, sym, dates, today)
    candidates = [r for r in (existing, cached) if r]
    for row in candidates:
        if row["coverage"] == "COMPLETE":
            return row
    try:
        fetched = fetch_completed_history(sym, dates, source_errors)
        candidates.append(fetched)
    except Exception as exc:
        # Preserve only previously validated data; never synthesize missing days or mix sources.
        if source_errors is not None and not source_errors:
            source_errors["history"] = _source_error(exc)
        if not candidates:
            raise ValueError("HISTORY_SOURCE_UNAVAILABLE") from None
    return max(candidates, key=lambda row: len(row["daily"]))


RESEARCH_STAGES = {"STARTING", "CONTINUING", "ACCELERATING", "DIVERGING", "REPAIRING", "WEAKENING", "INVALIDATED", "UNRESOLVED"}
RESEARCH_UPDATES = {"CONFIRMED", "REVISED", "FALSIFIED", "UNRESOLVED"}
RESEARCH_FLAGS = {"STRUCTURE_INTACT", "STRUCTURE_BREAK", "BREAKOUT", "PULLBACK", "FAILED_BREAKOUT",
                  "VOLUME_SUPPORT", "VOLUME_CONFLICT", "FUND_SUPPORT", "FUND_CONFLICT",
                  "BOARD_SUPPORT", "BOARD_CONFLICT", "MARKET_SUPPORT", "MARKET_CONFLICT", "DATA_LIMITED"}


def checked_research(record, day):
    """Read only a whitelisted, non-personal market hypothesis from the existing archive."""
    if not isinstance(record, dict):
        return None
    keys = {"basis", "source_run_id", "slot", "scan_at", "trend_stage", "hypothesis_update", "flags"}
    if set(record) != keys or record.get("basis") != "AI_MARKET_HYPOTHESIS_NOT_FACT":
        return None
    try:
        slot = dt.datetime.fromisoformat(record["slot"])
        scan = dt.datetime.fromisoformat(record["scan_at"])
        if slot.tzinfo is None or scan.tzinfo is None:
            return None
        slot=slot.astimezone(probe.TZ)
        scan=scan.astimezone(probe.TZ)
        label=slot.strftime("%H:%M")
        if (slot.date().isoformat()!=day or scan.date().isoformat()!=day
                or label not in probe.SLOTS or slot.second or slot.microsecond or scan<slot):
            return None
        # Research time is not the first snapshot-read time.
        # Quote-relative freshness is verified by the consumer before writing.
        session_end=dt.time(11,30) if slot.hour<12 else dt.time(15)
        next_slots=[dt.time.fromisoformat(x) for x in probe.SLOTS
                    if slot.time()<dt.time.fromisoformat(x)<session_end]
        cutoff=dt.datetime.combine(slot.date(),min(next_slots+[session_end]),probe.TZ)
        if scan>=cutoff:
            return None
        if not isinstance(record["source_run_id"], str) or not record["source_run_id"]:
            return None
        if record["trend_stage"] not in RESEARCH_STAGES or record["hypothesis_update"] not in RESEARCH_UPDATES:
            return None
        flags = record["flags"]
        if not isinstance(flags, list) or len(flags) != len(set(flags)) or not set(flags) <= RESEARCH_FLAGS:
            return None
    except (ValueError, TypeError, KeyError):
        return None
    return {k: record[k] for k in sorted(keys)}


def _archive_days(archive, today):
    if (not isinstance(archive, dict) or archive.get("schema_version") != 1
            or archive.get("result_kind") != "a_share_intraday_crossday_archive"
            or not isinstance(archive.get("days"), list)):
        raise ValueError("ARCHIVE_SCHEMA")
    for d in archive["days"]:
        if not isinstance(d, dict) or not isinstance(d.get("trade_date"), str):
            raise ValueError("ARCHIVE_ROWS")
        if dt.date.fromisoformat(d["trade_date"]).isoformat() != d["trade_date"] or d["trade_date"] > today:
            raise ValueError("ARCHIVE_DATE")
        if set(d)-{"trade_date","focus_stocks","focus_research"}:
            raise ValueError("ARCHIVE_ROW_SCHEMA")
        if any(not isinstance(d.get(k, {}), dict) for k in ("focus_stocks", "focus_research")):
            raise ValueError("ARCHIVE_ROW_SCHEMA")
    days = {d["trade_date"]: d for d in archive["days"]}
    if len(days) != len(archive["days"]):
        raise ValueError("ARCHIVE_DUPLICATE_DATE")
    return days


def merge_focus_research(archive, day, updates):
    """Merge the consumer's verified records without writing files or synthesizing observations."""
    days = _archive_days(archive, day)
    if not updates:
        return archive
    entry = days.get(day, {"trade_date": day, "focus_stocks": {}})
    research = dict(entry.get("focus_research", {}))
    for code, record in updates.items():
        clean = checked_research(record, day)
        if clean is None or not (isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()):
            raise ValueError("ARCHIVE_RESEARCH_INVALID")
        prior = checked_research(research.get(code), day)
        if prior and dt.datetime.fromisoformat(prior["scan_at"]) > dt.datetime.fromisoformat(clean["scan_at"]):
            continue
        research[code] = clean
    days[day] = {**entry, "focus_research": research}
    return {**archive, "days": list(days.values())}


def archive_context(root, previous, today, symbols):
    """Reuse the existing archive; never expose role, size, cost or private actions."""
    path = root / "research/intraday_crossday_archive.json"
    empty = {sym: [] for sym in symbols}
    try:
        archive = load(path)
        days = _archive_days(archive, today)
    except (OSError, ValueError, TypeError, KeyError):
        return None, empty, "ARCHIVE_UNAVAILABLE"
    old_day = previous.get("trade_date", "")
    # Save the most recent valid scan per code per day, including earlier same-day
    # scans, so a later failed quote does not erase the last valid observation.
    if old_day and old_day <= today:
        observations = {}
        for sym, row in previous.get("stocks", {}).items():
            if not isinstance(row, dict) or row.get("core_gate") != "CORE_VALID":
                continue
            c = row.get("components") or {}
            quote = next((c.get(k, {}).get("data", {}) for k in ("tencent_quote", "sina_quote")
                          if c.get(k, {}).get("data", {}).get("quality") == "LIVE"), None)
            if not quote or quote.get("symbol") != sym or str(quote.get("quote_at", ""))[:10] != old_day:
                continue
            try:
                price, change = frozen.numeric(quote["price"]), frozen.numeric(quote["change_pct"])
                stamp = dt.datetime.fromisoformat(quote["quote_at"])
                slot = dt.datetime.fromisoformat(previous["slot"])
                if price <= 0 or not -2 <= (stamp-slot).total_seconds() <= 240:
                    continue
                ratio = row.get("metrics", {}).get("same_time_volume_ratio")
                ratio = frozen.numeric(ratio) if ratio is not None else None
                if ratio is not None and ratio <= 0:
                    ratio = None
            except (ValueError, TypeError, KeyError):
                continue
            observations[sym[2:]] = {"observed_at": quote["quote_at"], "price": price,
                                     "change_pct": change, "source_run_id": previous["run_id"],
                                     "slot": previous["slot"], "same_time_volume_ratio": ratio,
                                     "basis": "LAST_VALID_FOCUS_SCAN_NOT_OFFICIAL_CLOSE"}
        if observations:
            entry = days.setdefault(old_day, {"trade_date": old_day})
            focus = entry.setdefault("focus_stocks", {})
            for code, obs in observations.items():
                existing = focus.get(code)
                if not isinstance(existing, dict) or obs["observed_at"] > str(existing.get("observed_at", "")):
                    focus[code] = obs
    ordered = [days[d] for d in sorted(days)[-ARCHIVE_LIMIT:]]
    archive = {**archive, "days": ordered}
    # Today is retained in the archive but NEVER treated as cross-day evidence.
    completed = [d for d in ordered if d["trade_date"] < today and (d.get("focus_stocks") or d.get("focus_research"))][-RESEARCH_LIMIT:]
    context = {}
    for sym in symbols:
        code = sym[2:]
        records = []
        for day in completed:
            focus = (day.get("focus_stocks") or {}).get(code)
            research = checked_research((day.get("focus_research") or {}).get(code), day["trade_date"])
            if isinstance(focus, dict) and focus.get("basis") != "LAST_VALID_FOCUS_SCAN_NOT_OFFICIAL_CLOSE":
                focus = None
            # Public market observations and model hypotheses are different evidence types.
            if isinstance(focus, dict) or research:
                records.append({"trade_date": day["trade_date"],
                                "focus_observation": focus if isinstance(focus, dict) else None,
                                "focus_research": research})
        context[sym] = records
    return archive, context, "AVAILABLE" if any(context.values()) else "NO_MATCHING_HISTORY"
