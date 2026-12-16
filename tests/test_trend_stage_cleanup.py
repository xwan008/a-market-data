import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.cleanup_trend_stage import cleanup


class StageCleanupTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True,
                                       stderr=subprocess.PIPE).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("init", "-q", "--bare", "../remote")
        self.git("remote", "add", "origin", (self.root.parent / "remote").as_uri())
        self.branch = "trend-publish/" + "a" * 32
        self.ref = "refs/heads/" + self.branch
        self.research = self.root / "research"
        self.research.mkdir()
        (self.research / "trend_health.json").write_text("unchanged")
        source = self.commit("baseline")
        self.git("switch", "-qc", self.branch)
        folder = self.research / ".trend-publish"
        folder.mkdir()
        draft = folder / "draft_registry.json"
        draft.write_text("draft")
        receipt = dict(status="PASS", stage_ref=self.ref, source_commit=source,
                       draft_commit=self.commit("draft"), draft_blob_sha=self.git("hash-object", str(draft)))
        for name in ("registry", "health", "handoff"):
            path = self.research / ("trend_" + name + ".json")
            if not path.exists():
                path.write_text(name)
            receipt["proposed_" + name + "_blob_sha"] = self.git("hash-object", str(path))
        (folder / "result.json").write_text(json.dumps(receipt))
        self.stage = self.commit("stage")
        self.git("push", "origin", self.branch)
        self.git("switch", "-q", "main")
        self.git("checkout", self.stage, "--", "research/trend_registry.json", "research/trend_handoff.json")
        self.marker = "Trend-Stage: " + self.branch + " " + self.stage

    def publish(self, marker):
        self.commit("publish\n\n" + marker)
        self.git("push", "origin", "main")

    def test_direct_publish_never_deletes_a_branch(self):
        self.publish("")
        cleanup(self.root)
        self.assertTrue(self.git("ls-remote", "origin", self.ref))

    def test_success_deletes_only_the_exact_stage(self):
        self.publish(self.marker)
        self.git("push", "origin", "HEAD:refs/heads/unrelated")
        cleanup(self.root)
        self.assertFalse(self.git("ls-remote", "origin", self.ref))
        self.assertTrue(self.git("ls-remote", "origin", "refs/heads/unrelated"))
        self.assertTrue(self.git("ls-remote", "origin", "refs/heads/main"))

    def test_mismatched_file_preserves_stage(self):
        (self.research / "trend_health.json").write_text("wrong")
        self.publish(self.marker)
        with self.assertRaisesRegex(ValueError, "READBACK_MISMATCH"):
            cleanup(self.root)
        self.assertTrue(self.git("ls-remote", "origin", self.ref))

    def test_unsafe_marker_rejected(self):
        self.publish(self.marker.replace(self.branch, "main"))
        with self.assertRaisesRegex(ValueError, "INVALID_TREND_STAGE_MARKER"):
            cleanup(self.root)

    def test_concurrent_update_prevents_deletion(self):
        self.publish(self.marker)
        newer = self.git("commit-tree", self.stage + "^{tree}", "-p", self.stage, "-m", "new draft")
        original = subprocess.check_output

        def advance(args, **kwargs):
            if args[1] == "push" and args[2].startswith("--force-with-lease="):
                original(["git", "push", "origin", newer + ":" + self.ref], cwd=self.root)
            return original(args, **kwargs)

        with patch("subprocess.check_output", side_effect=advance), self.assertRaises(subprocess.CalledProcessError):
            cleanup(self.root)
        self.assertTrue(self.git("ls-remote", "origin", self.ref).startswith(newer))
