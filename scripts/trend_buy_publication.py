"""Publish the validated formal pair on top of independent data updates only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from .trend_buy_revision import preopen_window

FORMAL = "research/trend_buy_formal_result.json"
HANDOFF = "research/trend_buy_handoff.json"
INDEPENDENT = ("validation/archive/**", "validation/prices/**",
               "validation/results/**", "research/global_digest_latest.json")


def publish_pair(root):
    root = Path(root)

    def git(*args, env=None):
        return subprocess.check_output(["git", *args], cwd=root, env=env, text=True).strip()

    def fetch_main():
        git("fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
        return git("rev-parse", "origin/main")

    base = git("rev-parse", "HEAD")
    day = json.loads((root / FORMAL).read_bytes())["trade_date"]
    blobs = {path: git("hash-object", "-w", "--no-filters", path) for path in (FORMAL, HANDOFF)}
    if json.loads((root / HANDOFF).read_bytes())["source_formal_blob_sha"] != blobs[FORMAL]:
        raise ValueError("FORMAL_HANDOFF_BLOB_MISMATCH")

    tip = fetch_main()
    for attempt in range(3):
        git("merge-base", "--is-ancestor", base, tip)
        # An unknown path or any changed business input invalidates this computation.
        if git("diff", "--name-only", "-z", "--no-renames", base, tip, "--", ".",
               *(":(exclude)" + path for path in INDEPENDENT)):
            raise ValueError("FORMAL_BASE_CHANGED")
        # Do not stage rebuilt local market data or overwrite independent commits.
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
            git("read-tree", tip, env=env)
            for path, sha in blobs.items():
                git("update-index", "--add", "--cacheinfo", f"100644,{sha},{path}", env=env)
            tree = git("write-tree", env=env)
        commit = git("commit-tree", tree, "-p", tip, "-m",
                     "research: sole formal locked TOP1 result and handoff")
        if not preopen_window(day):
            raise ValueError("NEXT_SESSION_OPEN_NO_PUBLISH")
        try:
            git("push", "origin", commit + ":refs/heads/main")
        except subprocess.CalledProcessError:
            current = fetch_main()
            # The server may have accepted the push before the connection failed.
            if git("merge-base", commit, current) != commit:
                if current == tip or attempt == 2:
                    raise
                tip = current
                continue
        else:
            current = fetch_main()
        git("merge-base", "--is-ancestor", commit, current)
        for path, sha in blobs.items():
            if git("rev-parse", current + ":" + path) != sha:
                raise ValueError("FORMAL_READBACK_MISMATCH:" + path)
        # The report view compares local HEAD with the fetched origin/main.
        git("update-ref", "HEAD", commit, base)
        return commit
