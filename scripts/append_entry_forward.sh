#!/usr/bin/env bash
# Research-only append, after the existing official publication's successful readback.
# Never amend, overwrite, or force-push; conflicts surface as optional research failure.
set -euo pipefail
mode="$1"
source_commit="$(git rev-parse HEAD)"
git fetch origin main --quiet
git merge-base --is-ancestor "$source_commit" origin/main
dir="$(mktemp -d)"
trap 'git worktree remove --force "$dir/tree" || true; rm -rf "$dir"' EXIT
git worktree add --detach "$dir/tree" origin/main
(
 cd "$dir/tree"
 git config user.name "github-actions[bot]"
 git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
 python -m scripts.trend_buy_entry_forward "$mode" --source-commit "$source_commit"
 git add -A -- research/entry_forward_v1/
 if git diff --cached --quiet; then exit 0; fi
 git diff --cached --name-status | while IFS=$'\t' read -r change path; do
   test "$change" = A
   [[ "$path" == research/entry_forward_v1/* ]]
 done
 git commit -m "research: append prospective TOP1 entry evidence ($mode)"
 for attempt in 1 2 3; do
   git fetch origin main --quiet
   git rebase origin/main || { git rebase --abort; exit 1; }
   if git push origin HEAD:main; then
     git fetch origin main --quiet
     git merge-base --is-ancestor HEAD origin/main
     for path in $(git diff-tree --no-commit-id --name-only -r HEAD); do
       git show "origin/main:$path" | cmp - "$path"
     done
     exit 0
   fi
 done
 exit 1
)
