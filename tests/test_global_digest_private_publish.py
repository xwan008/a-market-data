"""Offline tests for bounded private snapshot publication (no network)."""
import base64
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from publish_global_digest_private import publish, validate, ROOT, FILE, REPO, BRANCH

NOW=dt.datetime(2026,12,12,11,45,tzinfo=dt.timezone.utc)

def payload():
    return {
        "schema_version":3,"result_kind":"global_digest",
        "scheduled_at":"2026-12-12T11:40:00+00:00",
        "prepared_at":"2026-12-12T11:41:00+00:00",
        "edition":{"date":"2026-12-12","session":"evening"},
        "run_id":"123","current_window_feed_candidates":[
            {"title":"fixture","research_material":{"text":"x"*300}}],
        "material_coverage":{"candidate_count":1,"with_text":1}
    }

def encode(d):
    return json.dumps(d,separators=(",",":")).encode()

class Fake:
    def __init__(self,private=True,existing=None):
        self.private=private
        self.existing=existing
        self.writes=[]
        self.corrupt=False
    def __call__(self,method,url,data=None,missing_ok=False):
        if method=="GET" and url==ROOT:
            return {"full_name":REPO,"private":self.private,
                    "visibility":"private" if self.private else "public","default_branch":BRANCH}
        if method=="GET" and url==FILE+"?ref="+BRANCH:
            return self.existing
        if method=="PUT" and url==FILE:
            self.writes.append(data)
            self.existing={"sha":"new","content":data["content"] if not self.corrupt else "e30="}
            return {}
        raise AssertionError("unexpected request")

class PrivatePublishTests(unittest.TestCase):
    def test_create_and_verified_readback(self):
        f=Fake()
        raw=encode(payload())
        self.assertEqual(publish(raw,f,NOW)["with_text"],1)
        self.assertEqual(base64.b64decode(f.writes[0]["content"]),raw)
        self.assertEqual(len(f.writes),1)
        publish(raw,f,NOW)
        self.assertEqual(len(f.writes),1)

    def test_public_destination_blocked(self):
        f=Fake(private=False)
        with self.assertRaisesRegex(ValueError,"DESTINATION_NOT_PRIVATE"):
            publish(encode(payload()),f,NOW)
        self.assertFalse(f.writes)

    def test_bound_and_coverage(self):
        d=payload()
        d["current_window_feed_candidates"][0]["research_material"]["text"]="x"*301
        with self.assertRaisesRegex(ValueError,"INVALID_MATERIAL"):
            validate(encode(d),NOW)
        d=payload()
        d["material_coverage"]["with_text"]=0
        with self.assertRaisesRegex(ValueError,"MATERIAL_COVERAGE_MISMATCH"):
            validate(encode(d),NOW)

    def test_edition_and_expiry(self):
        d=payload()
        d["edition"]["session"]="morning"
        with self.assertRaisesRegex(ValueError,"EDITION_MISMATCH"):
            validate(encode(d),NOW)
        with self.assertRaisesRegex(ValueError,"EDITION_NO_LONGER_CURRENT"):
            validate(encode(payload()),NOW+dt.timedelta(hours=12))

    def test_older_write_rejected(self):
        d=payload()
        d["prepared_at"]="2026-12-12T11:42:00+00:00"
        f=Fake(existing={"sha":"old","content":base64.b64encode(encode(d)).decode()})
        with self.assertRaisesRegex(ValueError,"NEWER_SNAPSHOT_EXISTS"):
            publish(encode(payload()),f,NOW)
        self.assertFalse(f.writes)

    def test_readback_mismatch(self):
        f=Fake()
        f.corrupt=True
        with self.assertRaisesRegex(ValueError,"PRIVATE_READBACK_MISMATCH"):
            publish(encode(payload()),f,NOW)

if __name__=="__main__":
    unittest.main()
