#!/usr/bin/env bash
# Auto-update, run as root by eink-update.timer every 5 minutes.
#
# Fetches origin/main into /opt/eink/repo. When it moved, checks out the new commit
# and hands over to the *new* apply.sh, so the update logic updates itself too.
# `update.sh --force` re-applies the current commit.
set -euo pipefail

REPO="${EINK_REPO:-/opt/eink/repo}"
STATE=/var/lib/eink-update
mkdir -p "$STATE"
cd "$REPO"

git fetch -q --depth 1 origin main
new="$(git rev-parse FETCH_HEAD)"
# The last commit that applied cleanly (apply.sh records it). Comparing against it rather
# than HEAD retries an update that failed halfway, e.g. when pip lost the network.
cur="$(cat "$STATE/current" 2>/dev/null || true)"

if [[ "${1:-}" == "--force" ]]; then
  exec "$REPO/device/deploy/apply.sh" "" "$(git rev-parse HEAD)"
fi
[[ "$new" == "$cur" ]] && exit 0
if [[ -f "$STATE/bad" && "$(cat "$STATE/bad")" == "$new" ]]; then
  exit 0  # this commit failed its health check and was rolled back; wait for the next one
fi
if [[ -e /run/einkd/hold ]]; then
  echo "Wi-Fi setup is in progress; updating to ${new:0:7} later"
  exit 0
fi

echo "updating ${cur:0:7} -> ${new:0:7}"
git checkout -q --force --detach "$new"
exec "$REPO/device/deploy/apply.sh" "$cur" "$new"
