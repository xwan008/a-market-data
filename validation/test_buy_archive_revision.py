"""Regression of effective archive versioning, no live quotes or model calls."""
import json
import tempfile
import unittest
from pathlib import Path

from analyze import compile_results
from buy_archive_revision import (FORMAL, HANDOFF, PAIR, sha_blob, pair_identity,
                                  promote_revision, read_effective_formal,
                                  verify_effective_archive, write_json)

DAY = "2026-11-30"
UPSTREAM = "verified-upstream-sha"


def raw(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def make_pair(run, code, previous=None, kind="manual_full_rerun", day=DAY):
    item = {"code": code, "company_name": code, "trend_name": "PCB", "rank": 1}
    f = {"trade_date": day, "run_id": run, "mode": "FORMAL", "status": "COMPLETE",
         "production_eligible": True, "selection_policy": "MODEL_TOP1_V1_6_R1",
         "top1_decisions": [{"top1_code": code, "risk_status": "WAIT"}],
         "python_top5_by_industry": [{"selected_codes": [code]}],
         "ready": [], "wait": [item], "uncertain": [], "drop": [],
         "fresh_mainline_provenance": {"industry_handoff_sha": UPSTREAM}}
    if previous is not None:
        identity = pair_identity(previous, day)
        audit = {"supersedes_run_id": identity["run_id"],
                 "supersedes_formal_blob_sha": identity["formal_blob_sha"],
                 "supersedes_handoff_blob_sha": identity["handoff_blob_sha"]}
        if kind == "manual_full_rerun":
            audit.update(mode="USER_AUTHORIZED_FULL_RERUN", trade_date=day,
                         request_id="user-authorized", reason="test",
                         requested_at="2026-12-01T08:00:00+08:00")
        else:
            audit.update(reason="RETRY_INCOMPLETE_RESEARCH_BEFORE_NEXT_OPEN",
                         retried_industries=["S270202"])
        f[kind] = audit
    fraw = raw(f)
    h = {"trade_date": day, "source_run_id": run, "source_formal_blob_sha": sha_blob(fraw),
         "status": "COMPLETE", "shadow": False, "selection_policy": f["selection_policy"],
         "items": [{"code": code}]}
    return fraw, raw(h)


def seed(folder, pair):
    folder.mkdir(parents=True)
    for name, data in zip(PAIR, pair):
        (folder / name).write_bytes(data)
    write_json(folder / "manifest.json", {
        "trade_date": DAY, "research_run_id": json.loads(pair[0])["run_id"],
        "archive_policy": "immutable_point_in_time_after_close",
        "sources": {FORMAL: {"git_blob_sha": sha_blob(pair[0])},
                    HANDOFF: {"git_blob_sha": sha_blob(pair[1])},
                    "trend_handoff.json": {"git_blob_sha": UPSTREAM}}})
    write_json(folder / "trend_registry.json", {"trade_date": DAY})
    write_json(folder / "trend_handoff.json", {"signals": []})
    write_json(folder / "universe.json", {})


class BuyArchiveRevisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.folder = self.base / "archive" / DAY
        self.first = make_pair("first", "002913")
        self.second = make_pair("second", "002916", self.first)
        seed(self.folder, self.first)

    def test_authorized_replacement_preserves_exact_original_and_metrics(self):
        original_manifest = (self.folder / "manifest.json").read_bytes()
        self.assertEqual(promote_revision(self.folder, self.first, self.second), "revised")
        backup = self.folder / "revisions" / "first"
        self.assertEqual((backup / FORMAL).read_bytes(), self.first[0])
        self.assertEqual((backup / HANDOFF).read_bytes(), self.first[1])
        self.assertEqual((backup / "manifest.json").read_bytes(), original_manifest)
        self.assertEqual(read_effective_formal(self.folder)["run_id"], "second")
        self.assertEqual(promote_revision(self.folder, self.first, self.second), "existing")
        summary = compile_results(self.base)
        self.assertEqual(summary["stock_signals"], 1)
        stocks = json.loads((self.base / "results" / "stocks.json").read_bytes())["items"]
        self.assertEqual([(x["code"], x["source_run_id"]) for x in stocks],
                         [("002916", "second")])

    def test_two_revisions_and_chain_corruption_fail_closed(self):
        promote_revision(self.folder, self.first, self.second)
        third = make_pair("third", "002815", self.second, "preopen_recovery")
        promote_revision(self.folder, self.second, third)
        self.assertEqual(verify_effective_archive(self.folder)["run_id"], "third")
        (self.folder / "revisions" / "first" / FORMAL).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            read_effective_formal(self.folder)

    def test_wrong_predecessor_or_missing_authorization_rejected(self):
        unrelated = make_pair("unrelated", "002384")
        for candidate in (make_pair("wrong", "002916", unrelated),
                          make_pair("unauthorized", "002916")):
            with self.assertRaises(ValueError):
                promote_revision(self.folder, self.first, candidate)
        self.assertEqual((self.folder / FORMAL).read_bytes(), self.first[0])
        self.assertFalse((self.folder / "revisions").exists())

    def test_invalid_handoff_or_wrong_date_rejected(self):
        with self.assertRaises(ValueError):
            promote_revision(self.folder, self.first, (self.second[0], self.first[1]))
        other = make_pair("other", "002916", day="2026-12-01")
        with self.assertRaises(ValueError):
            promote_revision(self.folder, self.first, other)
        self.assertEqual((self.folder / HANDOFF).read_bytes(), self.first[1])

    def test_missing_history_never_falls_back(self):
        promote_revision(self.folder, self.first, self.second)
        path = self.folder / "manifest.json"
        m = json.loads(path.read_bytes())
        del m["buy_revision_history"]
        write_json(path, m)
        with self.assertRaises(ValueError):
            read_effective_formal(self.folder)

    def test_real_20261130_migration(self):
        folder = Path(__file__).resolve().parent / "archive" / DAY
        effective = verify_effective_archive(folder)
        self.assertEqual(effective["run_id"], "trend-buy-formal-main-46542266745")
        pcb = next(g for g in effective["top1_by_industry"] if g["industry_code"] == "S270202")
        self.assertEqual(pcb["items"][0]["code"], "002916")
        old = folder / "revisions" / "trend-buy-formal-main-46406099522"
        self.assertEqual(sha_blob((old / FORMAL).read_bytes()),
                         "6d44c084b432fd75ff54f768a4dfb5a3691ff25a")
        self.assertEqual(sha_blob((old / HANDOFF).read_bytes()),
                         "10a7cbe34c93df379dc55cbb7cf6147701a23122")
        self.assertEqual(sha_blob((folder / FORMAL).read_bytes()),
                         "4514dbaf7b095dbf89fb00a323f1330fb1a4581c")


if __name__ == "__main__":
    unittest.main()
