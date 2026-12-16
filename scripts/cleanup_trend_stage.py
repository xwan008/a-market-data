"""Remove only a fallback branch explicitly identified by a validated main push."""
import json
import re
import subprocess


def cleanup(root="."):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    message = git("log", "-1", "--format=%B", "HEAD")
    markers = [line for line in message.splitlines() if line.startswith("Trend-Stage:")]
    if not markers:
        return
    marker = re.fullmatch(r"Trend-Stage: (trend-publish/[0-9a-f]{32}) ([0-9a-f]{40})", markers[0])
    if len(markers) != 1 or not marker or not message.endswith(markers[0]):
        raise ValueError("INVALID_TREND_STAGE_MARKER")
    branch, stage = marker.groups()
    ref = "refs/heads/" + branch
    git("fetch", "--no-tags", "--depth=3", "--filter=blob:none", "origin", ref)
    if git("rev-parse", "FETCH_HEAD") != stage:
        raise ValueError("TREND_STAGE_MOVED")

    receipt = json.loads(git("show", stage + ":research/.trend-publish/result.json"))
    if (receipt["status"] != "PASS" or receipt["stage_ref"] != ref
            or receipt["draft_commit"] != git("rev-parse", stage + "^")
            or receipt["source_commit"] != git("rev-parse", stage + "^^")
            or receipt["draft_blob_sha"] != git("rev-parse", stage + "^:research/.trend-publish/draft_registry.json")):
        raise ValueError("TREND_STAGE_RECEIPT_MISMATCH")

    git("fetch", "--no-tags", "--filter=blob:none", "origin", "refs/heads/main")
    git("merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD")
    for name in ("registry", "handoff", "health"):
        path = "research/trend_" + name + ".json"
        expected = receipt["proposed_" + name + "_blob_sha"]
        if any(git("rev-parse", commit + ":" + path) != expected
               for commit in (stage, "HEAD", "FETCH_HEAD")):
            raise ValueError("TREND_STAGE_READBACK_MISMATCH:" + name)

    # The server must reject deletion if anyone advanced this ref during readback.
    git("push", "--force-with-lease=" + ref + ":" + stage, "origin", ":" + ref)
    print("TREND_STAGE_CLEANED", branch)


if __name__ == "__main__":
    cleanup()
