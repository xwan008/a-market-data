"""Research-only request-to-capture chronology check, not a minute-level gate.

The scheduled edition identifies the request. Capture and model review may
finish later. No early collection, fixed consumer deadline or tail scan.
A request-bound receipt and byte hashes prevent reuse of another round.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
from global_digest_snapshot_research import stamp,BJ

def sha(raw): return hashlib.sha256(raw).hexdigest()

def evaluate(probe,snapshot,review,handoff,read_at,snapshot_sha,review_sha,request=None):
    if not all(d.get("mode")=="RESEARCH_ONLY" for d in (probe,snapshot,review,handoff)):
        raise ValueError("RESEARCH_INPUT_REQUIRED")
    if snapshot["cutoff_at"]!=handoff["cutoff_at"] or review["cutoff_at"]!=snapshot["cutoff_at"]:
        raise ValueError("CUTOFF_PAIR_MISMATCH")
    if review.get("input_snapshot_sha256")!=snapshot_sha or handoff.get("input_hashes")!={"snapshot_sha256":snapshot_sha,"session_review_sha256":review_sha}:
        raise ValueError("PAIR_DIGEST_MISMATCH")
    start=stamp(probe["started_at"]); end=stamp(probe["finished_at"])
    cutoff=stamp(snapshot["cutoff_at"])
    if not start<=end<=read_at or cutoff!=end or snapshot["probe_started_at"]!=probe["started_at"] or snapshot["probe_finished_at"]!=probe["finished_at"]:
        raise ValueError("ACTUAL_CAPTURE_TIME_MISMATCH")
    request_id=None
    requested_at=None
    if request is not None:
        if request.get("mode")!="RESEARCH_ONLY" or not request.get("request_id"):
            raise ValueError("INVALID_RESEARCH_REQUEST")
        request_id=request["request_id"]
        requested_at=stamp(request["requested_at"])
        if requested_at>start:
            raise ValueError("CAPTURE_PREDATES_REQUEST")
    return {"mode":"RESEARCH_ONLY","request_id":request_id,
            "requested_at":requested_at.isoformat() if requested_at else None,
            "actual_capture_cutoff_at":end.isoformat(),"capture_started_at":start.isoformat(),
            "artifact_read_at":read_at.isoformat(),"chronology_pass":True,
            "handoff_run_id":handoff["run_id"],
            "mechanical_market_count":handoff["market_mechanical_count"],
            "market_gaps":handoff["gaps"],"model_review_complete":False,
            "production_ready":False,"publication_gate":"BLOCKED_RESEARCH_ONLY"}

def self_test():
    start="2026-12-07T19:48:00+08:00"; end="2026-12-07T19:49:00+08:00"
    p={"mode":"RESEARCH_ONLY","started_at":start,"finished_at":end}
    s={"mode":"RESEARCH_ONLY","cutoff_at":end,"probe_started_at":start,"probe_finished_at":end}
    r={"mode":"RESEARCH_ONLY","cutoff_at":end,"input_snapshot_sha256":"s"}
    h={"mode":"RESEARCH_ONLY","cutoff_at":end,"input_hashes":{"snapshot_sha256":"s","session_review_sha256":"r"},"run_id":"fixture","market_mechanical_count":14,"gaps":[{"key":"hstech"}]}
    req={"mode":"RESEARCH_ONLY","request_id":"fixture","requested_at":"2026-12-07T19:45:00+08:00"}
    def check(at,request=req):
        return evaluate(p,s,r,h,stamp(at),"s","r",request)
    assert check("2026-12-07T19:50:00+08:00")["chronology_pass"]
    assert check("2026-12-07T20:05:00+08:00")["chronology_pass"]
    assert check("2026-12-07T20:05:00+08:00")["publication_gate"]=="BLOCKED_RESEARCH_ONLY"
    assert check("2026-12-07T20:05:00+08:00",None)["request_id"] is None
    for fn in (
        lambda:check("2026-12-07T19:48:00+08:00"),
        lambda:check("2026-12-08T08:00:00+08:00",{**req,"requested_at":"2026-12-08T07:45:00+08:00"}),
        lambda:evaluate(p,{**s,"cutoff_at":"2026-12-07T19:45:00+08:00"},r,h,stamp("2026-12-07T20:00:00+08:00"),"s","r",req),
        lambda:evaluate(p,s,r,h,stamp("2026-12-07T20:00:00+08:00"),"wrong","r",req),
    ):
        try: fn()
        except ValueError: pass
        else: raise AssertionError("invalid chronology or evidence accepted")
    print("8 request chronology checks passed; post-start collection and normal delays allowed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--request",type=Path)
    p.add_argument("--directory",type=Path,default=Path("."))
    p.add_argument("--output",type=Path,default=Path("global_digest_slot_review.json"))
    a=p.parse_args()
    if a.self_test: self_test();return
    root=a.directory
    pb=(root/"global_digest_probe.json").read_bytes()
    sb=(root/"global_digest_snapshot_research.json").read_bytes()
    rb=(root/"global_digest_session_review.json").read_bytes()
    hb=(root/"global_digest_model_handoff.json").read_bytes()
    request=json.loads(a.request.read_text()) if a.request else None
    out=evaluate(json.loads(pb),json.loads(sb),json.loads(rb),json.loads(hb),dt.datetime.now(dt.timezone.utc),sha(sb),sha(rb),request)
    a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({k:out[k] for k in ("request_id","actual_capture_cutoff_at","chronology_pass","publication_gate")}))
if __name__=="__main__": main()
