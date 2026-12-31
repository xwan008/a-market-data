"""Refresh SW2021 once in the weekly financial workflow, before shard enrichment."""
from __future__ import annotations

import argparse
import json
import ssl
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

from enrich_shards_with_industry import DATA_DIR, INDEX_PATH, read_json
from fetch_market import TZ, is_main_board, positive_number

SOURCE = "https://www.swsresearch.com/swindex/pdf/SwClass2021/"
ASSIGNMENTS = "StockClassifyUse_stock.xls"
CLASS_CODES = "SwClassCode_2021.xls"


def download(filename):
    # Some SW endpoints omit the issuer. Supply the public intermediate for
    # this request only, still verifying the hostname and the system root.
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cafile=str(Path(__file__).with_name("certs") /
                                         "geotrust-g2-tls-cn-2022-ca1.pem"))
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
               "Referer": "https://www.swsresearch.com/institute_sw/allIndex/downloadCenter/industryType"}
    for base in (SOURCE, SOURCE.replace("swsresearch", "swhyresearch")):
        try:
            with urlopen(Request(base + filename, headers=headers), timeout=16, context=ctx) as response:
                data = response.read()
                print("SW_WORKBOOK", filename, response.url, len(data), response.headers.get("Last-Modified"))
                if not data.startswith(bytes.fromhex("d0cf11e0")):
                    raise ValueError("expected industry XLS")
                return data
        except (OSError, ValueError) as exc:
            print("SW_WORKBOOK_UNAVAILABLE", base, filename, exc)
            if base != SOURCE:
                raise


def rows(filename, headers):
    import xlrd
    book = xlrd.open_workbook(file_contents=download(filename))
    sheet = book.sheet_by_index(0)
    keys = [str(s).strip() for s in sheet.row_values(0)]
    positions = [keys.index(key) for key in headers]
    for n in range(1, sheet.nrows):
        cells = [sheet.cell(n, i) for i in positions]
        yield tuple(xlrd.xldate_as_datetime(c.value, book.datemode).date().isoformat()
                    if c.ctype == xlrd.XL_CELL_DATE else str(c.value).strip().removesuffix(".0")
                    for c in cells)


def iso_day(value):
    if value.isdigit() and 20000 <= int(value) < 100000:
        return (date(1899, 12, 30) + timedelta(days=int(value))).isoformat()
    return date.fromisoformat(value[:10].replace("/", "-")).isoformat()


def asof_assignments(history, codes, day):
    """Choose by effective date, never by workbook row order or a future revision."""
    current = {}
    for symbol, start, sector, published in history:
        code = symbol.zfill(6)
        if code not in codes:
            continue
        effective = iso_day(start)
        updated = iso_day(published) if published else effective
        if effective > day or updated > day:
            continue
        key = (effective, updated)
        previous = current.get(code)
        if not previous or key > previous[0]:
            current[code] = key, sector
        elif key == previous[0] and sector != previous[1]:
            current[code] = key, None  # unresolved conflict: keep the previous verified row
    return current


def build(latest, old, history, taxonomy, stamp):
    day = date.fromisoformat(latest["trade_date"]).isoformat()
    if latest.get("market_status") not in ("closed", "closed_or_no_trade") or day < old["trade_date_reference"]:
        raise ValueError("requires a completed non-regressing close")
    stocks = latest["stocks"]
    prior = old["companies"]
    names = {code: (l1, l2, l3) for code, l1, l2, l3 in taxonomy
             if len(code) == 6 and code.isdigit() and l1 and l2 and l3}
    assignments = asof_assignments(history, stocks, day)
    companies, excluded, failed = {}, [], []
    added, changed = [], []
    for code, quote in sorted(stocks.items()):
        if len(code) != 6 or not code.isdigit() or not is_main_board(code):
            raise ValueError("unexpected security outside main board")
        previous = prior.get(code, {})
        mapped = previous.get("mapping_status") == "mapped"
        # Retain established membership through suspensions. Apply the existing
        # index's quote rule only to new entries at this weekly refresh.
        if not previous and not (
            quote.get("confidence") in ("high", "medium")
            and str(quote.get("price_time"))[:10] == day
            and all(positive_number(quote.get(k)) for k in ("open", "high", "low", "volume"))
        ):
            excluded.append(code)
            continue
        (effective, _), sector = assignments.get(code, (("", ""), None))
        if sector not in names or (mapped and effective < (previous.get("classification_change_date") or "")
                                   and "S" + sector != previous["industry_code"]):
            failed.append(code)
            if previous:
                companies[code] = previous
            continue
        sw3 = "S" + sector
        if not mapped:
            added.append(code)
        elif previous["industry_code"] != sw3:
            changed.append(code)
        l1, l2, l3 = names[sector]
        companies[code] = {
            "name": quote.get("name") or previous.get("name"),
            "source": "swsresearch_sw2021",
            "classification_standard": "申银万国行业分类标准",
            "industry_code": sw3, "sw_level1_code": sw3[:3], "sw_level1_name": l1,
            "sw_level2_code": sw3[:5], "sw_level2_name": l2,
            "sw_level3_code": sw3, "sw_level3_name": l3,
            "classification_change_date": effective, "last_verified_at": stamp,
            "mapping_status": "mapped",
        }
    total = len(stocks) - len(excluded)
    verified = total - len(failed)
    missing = sorted(set(failed) - companies.keys())
    unmapped = [c for c, row in companies.items() if row["mapping_status"] != "mapped"]
    count = len(companies) - len(unmapped)
    print("SW2021_REFRESH", day, "verified", verified, "of", total,
          "added", len(added), added[:10], "changed", len(changed), changed[:10],
          "unresolved", len(failed), failed[:10])
    # Apply the weekly workflow's existing coverage floor to fresh rows alone.
    if not stocks or verified < .97 * len(stocks):
        raise ValueError("insufficient SW2021 source coverage")
    return {
        "schema_version": old["schema_version"], "generated_at": stamp,
        "source": "swsresearch_sw2021", "source_files": [SOURCE + ASSIGNMENTS, SOURCE + CLASS_CODES],
        "taxonomy": old["taxonomy"], "trade_date_reference": day, "refresh_days": 7,
        "raw_main_board_snapshot_count": len(stocks), "main_board_universe_count": total,
        "research_universe_rule": "Retain existing members; new members require a current high/medium quote and positive open/high/low/volume at weekly refresh",
        "excluded_inactive_or_untradable_count": len(excluded),
        "excluded_inactive_or_untradable_codes": excluded,
        "attempted_refresh_count": total, "successful_refresh_count": verified,
        "failed_refresh_count": len(failed), "indexed_count": len(companies),
        "mapped_to_sw_level3_count": count, "coverage_pct": round(100 * len(companies) / total, 2),
        "mapped_pct": round(100 * count / total, 2), "status": "degraded" if failed else "ok",
        "missing_codes": missing, "unmapped_codes": unmapped,
        "failure_sample": {c: "unverified SW2021 assignment" for c in failed[:20]},
        "companies": companies,
    }


def refresh(output):
    latest = read_json(DATA_DIR / "latest.json", {})
    old = read_json(INDEX_PATH, {})
    history = rows(ASSIGNMENTS, ["股票代码", "计入日期", "行业代码", "更新日期"])
    taxonomy = rows(CLASS_CODES, ["行业代码", "一级行业名称", "二级行业名称", "三级行业名称"])
    result = build(latest, old, history, taxonomy, datetime.now(TZ).isoformat())
    if result["failed_refresh_count"]:
        print("::warning::Unverified SW2021 rows retained where available; see SW2021_REFRESH")
    tmp = output.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=INDEX_PATH)
    refresh(parser.parse_args().output)
