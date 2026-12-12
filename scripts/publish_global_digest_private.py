"""Publish the current bounded research snapshot to a dedicated PRIVATE repo.

Only production invokes this script. The destination is fixed, its privacy is
checked before writing, the token is read from a secret, and logs never contain
the request/response bodies, credentials, or source excerpts.
"""
from __future__ import annotations
import base64
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler

REPO = "xwan008/global-digest-private"
BRANCH = "main"
PATH = "research/global_digest_latest.json"
ROOT = "https://api.github.com/repos/" + REPO
FILE = ROOT + "/contents/" + PATH
MAX_SIZE = 900_000

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def client(token):
    opener = build_opener(NoRedirect())
    def request(method, url, data=None, missing_ok=False):
        if url not in (ROOT, FILE, FILE+"?ref="+BRANCH):
            raise ValueError("UNEXPECTED_DESTINATION")
        body=None if data is None else json.dumps(data).encode()
        req=Request(url,data=body,method=method,headers={
            "Authorization":"Bearer "+token,
            "Accept":"application/vnd.github+json",
            "X-GitHub-Api-Version":"2022-11-28",
            "Content-Type":"application/json",
            "User-Agent":"global-digest-private-handoff",
        })
        try:
            with opener.open(req,timeout=20) as res:
                return json.loads(res.read(3_000_001))
        except HTTPError as exc:
            if missing_ok and exc.code==404:
                return None
            raise RuntimeError("GITHUB_HTTP_"+str(exc.code)) from None
        except Exception:
            raise RuntimeError("GITHUB_REQUEST_FAILED") from None
    return request

def timestamp(s):
    d=dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        raise ValueError("NAIVE_TIMESTAMP")
    return d

def validate(raw, now):
    if len(raw)>MAX_SIZE:
        raise ValueError("PRIVATE_SNAPSHOT_TOO_LARGE")
    d=json.loads(raw)
    if d.get("schema_version")!=3 or d.get("result_kind")!="global_digest":
        raise ValueError("INVALID_PRIVATE_SCHEMA")
    slot=timestamp(d["scheduled_at"])
    if not slot<=now<slot+dt.timedelta(hours=12):
        raise ValueError("EDITION_NO_LONGER_CURRENT")
    bj=slot.astimezone(dt.timezone(dt.timedelta(hours=8)))
    if (bj.hour,bj.minute) not in {(7,40),(19,40)}:
        raise ValueError("INVALID_SLOT")
    if d["edition"]!={"date":bj.date().isoformat(),"session":"morning" if bj.hour==7 else "evening"}:
        raise ValueError("EDITION_MISMATCH")
    if not slot<=timestamp(d["prepared_at"])<=now:
        raise ValueError("INVALID_PREPARED_TIME")
    rows=d["current_window_feed_candidates"]
    for row in rows:
        m=row["research_material"]
        if not isinstance(m["text"],str) or len(m["text"])>300:
            raise ValueError("INVALID_MATERIAL")
        if any(k in row for k in ("description","content_encoded","body","full_text")):
            raise ValueError("UNBOUNDED_MATERIAL_FIELD")
    coverage=d["material_coverage"]
    if coverage["candidate_count"]!=len(rows) or coverage["with_text"]!=sum(bool(x["research_material"]["text"]) for x in rows):
        raise ValueError("MATERIAL_COVERAGE_MISMATCH")
    return d

def private_repo(request):
    repo=request("GET",ROOT)
    if repo.get("full_name","").lower()!=REPO.lower() or repo.get("private") is not True or repo.get("visibility")!="private":
        raise ValueError("DESTINATION_NOT_PRIVATE")
    if repo.get("default_branch")!=BRANCH:
        raise ValueError("UNEXPECTED_DEFAULT_BRANCH")

def publish(raw, request, now):
    d=validate(raw,now)
    private_repo(request)
    existing=request("GET",FILE+"?ref="+BRANCH,missing_ok=True)
    if existing:
        old=json.loads(base64.b64decode(existing["content"]))
        old_slot=timestamp(old["scheduled_at"])
        if old_slot>timestamp(d["scheduled_at"]) or (
            old_slot==timestamp(d["scheduled_at"]) and timestamp(old["prepared_at"])>timestamp(d["prepared_at"])
        ):
            raise ValueError("NEWER_SNAPSHOT_EXISTS")
        if base64.b64decode(existing["content"])==raw:
            return d["material_coverage"]
    body={"message":"data: refresh current digest "+str(d["run_id"]),
          "branch":BRANCH,"content":base64.b64encode(raw).decode("ascii")}
    if existing:
        body["sha"]=existing["sha"]
    request("PUT",FILE,body)
    private_repo(request)
    check=request("GET",FILE+"?ref="+BRANCH)
    if hashlib.sha256(base64.b64decode(check["content"])).digest()!=hashlib.sha256(raw).digest():
        raise ValueError("PRIVATE_READBACK_MISMATCH")
    return d["material_coverage"]

def main():
    token=os.environ.get("GLOBAL_DIGEST_HANDOFF_TOKEN")
    if not token:
        raise SystemExit("GLOBAL_DIGEST_HANDOFF_TOKEN_MISSING")
    try:
        raw=Path(sys.argv[1]).read_bytes()
        coverage=publish(raw,client(token),dt.datetime.now(dt.timezone.utc))
    except Exception as exc:
        # Avoid exception repr/traceback containing API response or source text.
        code=str(exc)
        if not code.replace("_","").isalnum() or len(code)>80:
            code=type(exc).__name__
        raise SystemExit("PRIVATE_HANDOFF_FAILED "+code) from None
    print("PRIVATE_HANDOFF_VERIFIED",coverage["candidate_count"],coverage["with_text"])

if __name__=="__main__":
    main()
