#!/usr/bin/env bash
# Prepare a fresh runner for a scout-only block: local branch refs + one
# read-only worktree pinned at the verified integration commit.
set -euo pipefail
cd "$GITHUB_WORKSPACE"

git config user.name "KazTwT"
git config user.email "323336409+KazTwT@users.noreply.github.com"
git fetch -q origin '+refs/heads/loop/*:refs/remotes/origin/loop/*'

for branch in integration fixer; do
  if ! git rev-parse --verify "refs/heads/loop/$branch" >/dev/null 2>&1; then
    git branch "loop/$branch" "origin/loop/$branch"
  fi
done

ROOT="$(dirname "$GITHUB_WORKSPACE")/$(basename "$GITHUB_WORKSPACE").loop"
SCOUT="$ROOT/scout"
mkdir -p "$ROOT"
if [ ! -e "$SCOUT/.git" ]; then
  git worktree add --detach "$SCOUT" origin/loop/integration
fi
echo "scout worktree: $SCOUT"
echo "integration: $(git rev-parse --short loop/integration)"
echo "fixer tip:   $(git rev-parse --short loop/fixer)"
