"""Read-only research projection of the exact formal intraday snapshot.

Keep live series, gates, historical daily data, fund evidence and provenance.
Only the bulky completed-session minute samples used for same-time volume
are summarized. The full original remains the authoritative public source.
No network, portfolio access, model calls or research decisions.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

VIEW_KIND = "intraday_focus_research_view_v1"
SOURCE_PATH = "research/intraday_focus_snapshot.json"
VIEW_PATH = "research/intraday_focus_view.json"


def blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def same_time_samples(components):
    """Original collector sample eligibility, with inputs available for review."""
    minute = components.get("minute", {}).get("data", {})
    history = components.get("same_time_history", {}).get("data", {})
    points = minute.get("points") or []
    label = points[-1]["time"] if points else None
    daily = {x["date"]: x["volume_raw"] for x in
             components.get("daily", {}).get("data", {}).get("bars", [])}
    summaries = []
    samples = []
    for session in history.get("sessions", []):
        ps = session["points"]
        end = ps[-1] if ps else None
        hist = daily.get(session["date"])
        matched = next((x for x in ps if x["time"] == label), None)
        usable = bool(end and len(ps) >= 240 and end["time"] == "1500"
                      and hist and abs(end["volume_raw"] - hist) / hist <= .02
                      and matched and matched["volume_raw"] > 0)
        if usable:
            samples.append(matched["volume_raw"])
        summaries.append({**{k: v for k, v in session.items() if k != "points"},
                          "point_count": len(ps), "first_point": ps[0] if ps else None,
                          "last_point": end, "matched_minute_point": matched,
                          "daily_volume_raw": hist, "comparable_sample": usable})
    return summaries, samples


def vwap_points(row):
    minute = row.get("components", {}).get("minute", {}).get("data", {})
    if (row.get("core_gate") != "CORE_VALID" or minute.get("quality") != "LIVE"
            or row.get("metrics", {}).get("volume_units_crosschecked") is not True):
        return None
    result = []
    for point in minute.get("points", []):
        v, a = point.get("cumulative_volume_raw"), point.get("cumulative_amount_raw")
        value = a / (v * 100) if finite(v) and finite(a) and v > 0 and a >= 0 else None
        result.append([point["time"], value])
    return result


def project(raw):
    source = json.loads(raw)
    if (source.get("schema_version") != 3 or source.get("result_kind") != "a_share_intraday_focus"
            or source.get("mode") != "FORMAL" or source.get("research_only") is not True
            or not isinstance(source.get("stocks"), dict)):
        raise ValueError("FORMAL_INTRADAY_SOURCE_REQUIRED")
    view = deepcopy(source)
    view.update(view_kind=VIEW_KIND, source_snapshot_path=SOURCE_PATH,
                source_snapshot_blob_sha=blob(raw))
    for row in view["stocks"].values():
        cs = row["components"]
        history = cs.get("same_time_history", {}).get("data", {})
        if "sessions" in history:
            summaries, _ = same_time_samples(cs)
            history["session_summaries"] = summaries
            history["raw_points_omitted"] = True
            del history["sessions"]
        row["vwap_by_minute"] = vwap_points(row)
    return view


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.snapshot.resolve() == args.output.resolve():
        raise ValueError("VIEW_MUST_NOT_OVERWRITE_SOURCE")
    raw = args.snapshot.read_bytes()
    value = project(raw)
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    args.output.write_text(payload, encoding="utf-8")
    print("FOCUS_MODEL_VIEW_BUILT", value["source_snapshot_blob_sha"],
          len(raw), len(payload.encode("utf-8")))


if __name__ == "__main__":
    main()
