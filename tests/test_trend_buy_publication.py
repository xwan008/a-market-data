import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import trend_buy_publication as pub
from scripts.trend_buy_price_prediction import predict


def git(cwd, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.remote = root = Path(tmp.name)
        self.job = root / "job"
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.name", "test")
        git(root, "config", "user.email", "test@example.invalid")
        git(root, "config", "receive.denyCurrentBranch", "updateInstead")
        self.advance(pub.FORMAL, "prior")
        self.advance(pub.HANDOFF, "prior")
        git(root, "clone", "-q", "--depth=1", root.as_uri(), "job")
        git(self.job, "config", "user.name", "test")
        git(self.job, "config", "user.email", "test@example.invalid")
        (self.job / pub.FORMAL).write_text('{"trade_date":"2026-12-16"}')
        sha = git(self.job, "hash-object", pub.FORMAL)
        (self.job / pub.HANDOFF).write_text(json.dumps({"source_formal_blob_sha": sha}))
        gate = patch.object(pub, "preopen_window", return_value=True)
        self.window = gate.start()
        self.addCleanup(gate.stop)

    def advance(self, path, content):
        target = self.remote / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        git(self.remote, "add", path)
        git(self.remote, "commit", "-qm", "concurrent update")

    def test_only_pair_published_after_independent_update_and_push_race(self):
        self.advance("validation/archive/day/sample.json", "archive")
        (self.job / "scratch").write_text("not for publication")
        git(self.job, "add", "scratch")

        def advance_once(day):
            if self.window.call_count == 1:
                self.advance("research/global_digest_latest.json", "digest")
            return True

        self.window.side_effect = advance_once
        sha = pub.publish_pair(self.job)
        self.assertEqual(self.window.call_count, 2)
        for root in (self.remote, self.job):
            self.assertEqual(git(root, "rev-parse", "HEAD"), sha)
        self.assertEqual(git(self.remote, "show", "HEAD:research/global_digest_latest.json"), "digest")
        self.assertEqual(git(self.remote, "show", "HEAD:validation/archive/day/sample.json"), "archive")
        changed = git(self.remote, "diff", "--name-only", "HEAD^", "HEAD").splitlines()
        self.assertEqual(set(changed), {pub.FORMAL, pub.HANDOFF})

    def test_lost_push_response_does_not_duplicate_publication(self):
        check_output = subprocess.check_output

        def lose_response(cmd, **kwargs):
            result = check_output(cmd, **kwargs)
            if cmd[:2] == ["git", "push"]:
                raise subprocess.CalledProcessError(1, cmd)
            return result

        with patch.object(subprocess, "check_output", side_effect=lose_response):
            sha = pub.publish_pair(self.job)
        self.assertEqual(git(self.remote, "rev-parse", "HEAD"), sha)
        self.assertEqual(self.window.call_count, 1)

    def test_mismatched_pair_cannot_advance_main(self):
        (self.job / pub.FORMAL).write_text('{"trade_date":"2026-12-16","changed":true}')
        with self.assertRaisesRegex(ValueError, "FORMAL_HANDOFF_BLOB_MISMATCH"):
            pub.publish_pair(self.job)
        self.assertEqual((self.remote / pub.FORMAL).read_text(), "prior")

    def test_changed_upstream_during_push_blocks_retry(self):
        def change_input(day):
            self.advance("research/trend_handoff.json", "changed")
            return True
        self.window.side_effect = change_input
        with self.assertRaisesRegex(ValueError, "FORMAL_BASE_CHANGED"):
            pub.publish_pair(self.job)
        self.assertEqual((self.remote / pub.FORMAL).read_text(), "prior")

    def test_retry_cannot_cross_open(self):
        def deadline(day):
            if self.window.call_count == 1:
                self.advance("validation/results/summary.json", "independent")
                return True
            return False
        self.window.side_effect = deadline
        with self.assertRaisesRegex(ValueError, "NEXT_SESSION_OPEN"):
            pub.publish_pair(self.job)
        self.assertEqual((self.remote / pub.HANDOFF).read_text(), "prior")

    def test_repeated_races_are_bounded(self):
        def race(day):
            self.advance("validation/prices/day.json", str(self.window.call_count))
            return True
        self.window.side_effect = race
        with self.assertRaises(subprocess.CalledProcessError):
            pub.publish_pair(self.job)
        self.assertEqual(self.window.call_count, 3)
        self.assertEqual((self.remote / pub.FORMAL).read_text(), "prior")


class PredictionTests(unittest.TestCase):
    def test_exact_published_float_on_both_python_versions(self):
        features = [7.488256424426631, 7.875762617859117, 0.1788708052427294,
                    -0.25527505350798396, 0.8153846153846149, 0.9838239193847781,
                    1.2065765049058605, 0.7722089631397501, 0.38239193847785774,
                    0.8130469371519483, 0.06924348145427837, 1, -1.058, 1.1014459874537612]
        result = predict("603920", "2026-12-16", 38.9, 2.6935714285714285, features)
        self.assertEqual(result["center_atr"], -0.24389956879809693)
        self.assertEqual(result["prediction_zone"], [37.23294980433027, 39.25312837575884])
