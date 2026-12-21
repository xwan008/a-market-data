"""Bounded samples. Public handoff contains references only, never reply text."""
from __future__ import annotations

import json
import os
import re
import time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from global_digest_research_material import clean
from global_digest_research_budget import compact_json

SAMPLE_LIMIT = 10_000
ZH = "https://www.zhihu.com/question/"
ANSWERS = "https://developer.zhihu.com/api/v1/content/question_answers"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, token=None, data=None):
    headers = {"User-Agent": "global-digest-collector", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if url.startswith(ANSWERS + "?"):
        headers["X-Request-Timestamp"] = str(int(time.time()))
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=compact_json(data).encode() if data else None, headers=headers)
    with build_opener(NoRedirect).open(req, timeout=5) as res:
        return json.loads(res.read(512 * 1024))


def zhihu(question, secret):
    query = urlencode({"QuestionUrl": question, "Limit": 5, "Offset": 0})
    body = request(ANSWERS + "?" + query, secret)
    if body.get("Code") != 0:
        raise ValueError("ANSWER_API_ERROR")
    rows = []
    for item in body["Data"]["Items"]:
        link = item.get("Url", "")
        if not re.fullmatch(re.escape(question) + r"/answer/\d+", link):
            continue
        text = clean(item.get("Summary"))
        if text:
            rows.append((link, None, text[:150]))
    return rows[:5]


def private_blob(payload, repo, token):
    # Explicit opt-in only. Never create a repo, branch, commit or public artifact.
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    if not owner or not re.fullmatch(re.escape(owner) + r"/[\w.-]+", repo) or repo.endswith(("/.", "/..")):
        raise ValueError("BAD_PRIVATE_DESTINATION")
    url = "https://api.github.com/repos/" + repo
    info = request(url, token)
    if info.get("private") is not True or info.get("full_name") != repo:
        raise ValueError("NOT_PRIVATE")
    blob = request(url + "/git/blobs", token, {"content": payload, "encoding": "utf-8"})
    if not re.fullmatch(r"[a-f0-9]{40}", blob["sha"]):
        raise ValueError("BAD_BLOB")
    return {"repo": repo, "sha": blob["sha"], "chars": len(payload)}


def sample(digest):
    secret = os.getenv("ZHIHU_ACCESS_SECRET")
    repo, token = os.getenv("DIGEST_PRIVATE_REPO"), os.getenv("DIGEST_PRIVATE_TOKEN")
    topics = {}
    for i, row in enumerate(digest["domestic_topic_candidates"], 1):
        match = re.match(r"https://www\.zhihu\.com/question/(\d+)/?(?:[?#]|$)", row["url"])
        if row["platform"] == "zhihu" and match:
            topics.setdefault(ZH + match[1], f"H{i}")
    status, refs, texts = {}, [], []
    if not secret:
        status["zhihu"] = "NOT_CONFIGURED"
    elif not topics:
        status["zhihu"] = "NO_TOPICS"
    else:
        failed = False
        for question, ref in list(topics.items())[:5]:
            try:
                answers = zhihu(question, secret)
            except Exception:
                failed = True
                continue
            for link, stamp, excerpt in answers:
                if any(r[1] == link for r in refs):
                    continue
                refs.append([ref, link, stamp])
                texts.append(excerpt)
        status["zhihu"] = ("PARTIAL" if refs else "PROBE_FAILED") if failed else "PROBE_OK"
    # Round-robin by topic so long answers cannot crowd out the last topics.
    groups = {}
    for ref, text in zip(refs, texts):
        groups.setdefault(ref[0], []).append((ref, text))
    public = {"status": status, "refs": [], "mode": "LINKS"}
    private = {"cutoff_at": digest["cutoff_at"], "texts": []}
    for round_no in range(5):
        for group in groups.values():
            if round_no >= len(group):
                continue
            ref, text = group[round_no]
            public["refs"].append(ref)
            private["texts"].append(text)
            if len(compact_json(public)) + len(compact_json(private)) > SAMPLE_LIMIT - 300:
                public["refs"].pop()
                private["texts"].pop()
    if repo or token:
        if not (repo and token):
            status["private"] = "CONFIG_ERROR"
        elif public["refs"]:
            try:
                public["blob"] = private_blob(compact_json(private), repo, token)
                public["mode"] = "PRIVATE"
            except Exception:
                status["private"] = "PROBE_FAILED"
    return public
