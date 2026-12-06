"""Validate real capture/consumption timing without changing formal schedules.

Research only. A capture finished before the slot keeps its actual cutoff.
The model must cover the remaining interval through the target slot.
An off-slot capture can never be relabeled as the scheduled edition.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
from global_digest_snapshot_research import stamp,BJ

CAPTURE_WINDOW=dt.timedelta(minutes=5)
CONSUME_WINDOW=dt.timedelta(minutes=10)

def sha(raw): return hashlib.sha256(raw).hexdigest()

def next_slot(now):
    now=now.astimezone(BJ)
    options=[now.replace(hour=7,minute=45,second=0,microsecond=0),
             now.replace(hour=19,minute=45,second=0,microsecond=0)]
    return next((s for s in options if now<=s+CONSUME_WINDOW),options[0]+dt.timedelta(days=1))

def evaluate(probe,snapshot,review,handoff,slot,read_at,snapshot_sha,review_sha):
    slot=slot.astimezone(BJ)
    if (slot.hour,slot.minute) not in ((7,45),(19,45)) or slot.second or slot.microsecond:
        raise ValueError("NOT_A_FORMAL_SLOT")
    if not all(d.get("mode")=="RESEARCH_ONLY" for d in (probe,snapshot,review,handoff)):
        raise ValueError("RESEARCH_INPUT_REQUIRED")
    if snapshot["cutoff_at"]!=handoff["cutoff_at"] or review["cutoff_at"]!=snapshot["cutoff_at"]:
        raise ValueError("CUTOFF_PAIR_MISMATCH")
    if review.get("input_snapshot_sha256")!=snapshot_sha or handoff.get("input_hashes")!={"snapshot_sha256":snapshot_sha,"session_review_sha256":review_sha}:
        raise ValueError("PAIR_DIGEST_MISMATCH")
    start=stamp(probe["started_at"]); end=stamp(probe["finished_at"])
    cutoff=stamp(snapshot["cutoff_at"])
    if not start<=end<=read_at or cutoff!=end or snapshot["probe_started_at"]!=probe["started_at"] or snapshot["probe_finished_at"]!=probe["finished_at"]:
        raise ValueError("ACTUAL_CAPTURE_CUTOFF_MISMATCH")
    reasons=[]
    if start<slot-CAPTURE_WINDOW: reasons.append("CAPTURE_TOO_EARLY_OR_OLD_ROUND")
    if end>slot: reasons.append("CAPTURE_AFTER_SLOT")
    if read_at<slot: reasons.append("BEFORE_SLOT")
    if read_at>slot+CONSUME_WINDOW: reasons.append("CONSUMER_TOO_LATE")
    return {"mode":"RESEARCH_ONLY","slot_id":slot.strftime("%Y-%m-%d_%H%M_BJT"),
            "target_cutoff_at":slot.isoformat(),"actual_capture_cutoff_at":end.isoformat(),
            "capture_started_at":start.isoformat(),"artifact_read_at":read_at.isoformat(),
            "capture_window_start":(slot-CAPTURE_WINDOW).isoformat(),
            "consumer_deadline":(slot+CONSUME_WINDOW).isoformat(),
            "slot_timing_pass":not reasons,"timing_blockers":reasons,
            "tail_scan_required":not reasons and end<slot,
            "tail_scan_from":end.isoformat() if not reasons and end<slot else None,
            "tail_scan_until":slot.isoformat() if not reasons and end<slot else None,
            "handoff_run_id":handoff["run_id"],
            "mechanical_market_count":handoff["market_mechanical_count"],
            "market_gaps":handoff["gaps"],"model_review_complete":False,
            "production_ready":False,"publication_gate":"BLOCKED_RESEARCH_ONLY"}

def self_test():
    import copy
    slot=stamp("2026-12-07T19:45:00+08:00")
    start="2026-12-07T19:41:00+08:00"; end="2026-12-07T19:42:00+08:00"
    p={"mode":"RESEARCH_ONLY","started_at":start,"finished_at":end}
    s={"mode":"RESEARCH_ONLY","cutoff_at":end,"probe_started_at":start,"probe_finished_at":end}
    r={"mode":"RESEARCH_ONLY","cutoff_at":end,"input_snapshot_sha256":"s"}
    h={"mode":"RESEARCH_ONLY","cutoff_at":end,"input_hashes":{"snapshot_sha256":"s","session_review_sha256":"r"},"run_id":"fixture","market_mechanical_count":14,"gaps":[{"key":"hstech"}]}
    def check(at,target=slot):
        return evaluate(p,s,r,h,target,stamp(at),"s","r")
    out=check("2026-12-07T19:46:00+08:00")
    assert out["slot_timing_pass"] and out["tail_scan_required"] and out["publication_gate"]=="BLOCKED_RESEARCH_ONLY"
    assert not check("2026-12-07T19:44:00+08:00")["slot_timing_pass"]
    assert not check("2026-12-07T19:56:00+08:00")["slot_timing_pass"]
    assert not check("2026-12-08T07:46:00+08:00",stamp("2026-12-08T07:45:00+08:00"))["slot_timing_pass"]
    late=copy.deepcopy(p);late["finished_at"]="2026-12-07T19:46:00+08:00"
    late_s={**s,"cutoff_at":late["finished_at"],"probe_finished_at":late["finished_at"]}
    late_r={**r,"cutoff_at":late["finished_at"]};late_h={**h,"cutoff_at":late["finished_at"]}
    assert not evaluate(late,late_s,late_r,late_h,slot,stamp("2026-12-07T19:47:00+08:00"),"s","r")["slot_timing_pass"]
    for bad in ({**s,"cutoff_at":slot.isoformat()},{**s,"probe_started_at":"2026-12-06T19:41:00+08:00"}):
        try: evaluate(p,bad,r,h,slot,stamp("2026-12-07T19:46:00+08:00"),"s","r")
        except ValueError: pass
        else: raise AssertionError("relabeled capture accepted")
    try: evaluate(p,s,r,h,slot,stamp("2026-12-07T19:46:00+08:00"),"wrong","r")
    except ValueError: pass
    else: raise AssertionError("mismatched bytes accepted")
    print("8 research slot boundary assertions passed (valid, early, late, stale, relabeled, digest mismatch)")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--slot",help="Explicit target slot, with timezone; default closest current/next Beijing slot")
    p.add_argument("--directory",type=Path,default=Path("."))
    p.add_argument("--output",type=Path,default=Path("global_digest_slot_review.json"))
    a=p.parse_args()
    if a.self_test: self_test();return
    root=a.directory
    pb=(root/"global_digest_probe.json").read_bytes()
    sb=(root/"global_digest_snapshot_research.json").read_bytes()
    rb=(root/"global_digest_session_review.json").read_bytes()
    hb=(root/"global_digest_model_handoff.json").read_bytes()
    at=dt.datetime.now(dt.timezone.utc)
    out=evaluate(json.loads(pb),json.loads(sb),json.loads(rb),json.loads(hb),stamp(a.slot) if a.slot else next_slot(at),at,sha(sb),sha(rb))
    a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({k:out[k] for k in ("slot_id","actual_capture_cutoff_at","slot_timing_pass","timing_blockers","tail_scan_required","publication_gate")}))
if __name__=="__main__": main()
