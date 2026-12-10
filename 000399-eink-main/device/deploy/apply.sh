#!/usr/bin/env bash
# Applies the checked-out commit of /opt/eink/repo. Called by update.sh with the old and
# new commit; an empty old commit applies everything (first install, --force).
#
# Updates only what changed: einkd (device/), eink-frame.py and its requirements, and the
# updater's own systemd units. If a service doesn't come back up, it rolls back to the
# old commit and skips the bad one until a newer commit arrives.
set -euo pipefail

OLD="${1:-}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
NEW="${2:-$(git -C "$REPO" rev-parse HEAD)}"
STATE=/var/lib/eink-update
mkdir -p "$STATE"

changed() {
  [[ -z "$OLD" ]] && return 0
  git -C "$REPO" cat-file -e "$OLD^{commit}" 2>/dev/null || return 0
  [[ -n "$(git -C "$REPO" diff --name-only "$OLD" "$NEW" -- "$@")" ]]
}

# --- the updater's own units ---------------------------------------------------------
reload=0
for unit in eink-update.service eink-update.timer; do
  if ! cmp -s "$REPO/device/deploy/$unit" "/etc/systemd/system/$unit"; then
    install -m 644 "$REPO/device/deploy/$unit" "/etc/systemd/system/$unit"
    reload=1
  fi
done
if [[ $reload -eq 1 ]]; then
  systemctl daemon-reload
  systemctl enable --quiet eink-update.timer
fi

restarted=()

# --- einkd ---------------------------------------------------------------------------
if changed device; then
  echo "==> einkd"
  apt=--skip-apt
  if [[ -z "$OLD" ]] || changed device/deploy/install.sh; then
    apt=""  # first install, or the package list may have changed
  fi
  "$REPO/device/deploy/install.sh" $apt
  restarted+=(einkd)
fi

# --- eink-frame.py -------------------------------------------------------------------
if systemctl cat eink-frame >/dev/null 2>&1 && changed scripts/eink-frame.py requirements.txt; then
  echo "==> eink-frame"
  user="$(systemctl show -p User --value eink-frame)"
  home="$(getent passwd "$user" | cut -d: -f6)"
  if changed requirements.txt; then
    runuser -u "$user" -- env PIP_CONFIG_FILE=/dev/null \
      "$home/.virtualenvs/pimoroni/bin/python" -m pip install -q -r "$REPO/requirements.txt"
  fi
  install -o "$user" -g "$user" -m 644 "$REPO/scripts/eink-frame.py" "$home/eink-frame/eink-frame.py"
  systemctl restart eink-frame
  restarted+=(eink-frame)
fi

# --- health check: did what we restarted stay up? ------------------------------------
failed=""
if [[ ${#restarted[@]} -gt 0 ]]; then
  sleep 20
  for svc in "${restarted[@]}"; do
    systemctl is-active --quiet "$svc" || failed="$failed $svc"
  done
fi

if [[ -n "$failed" ]]; then
  echo "health check failed:$failed" >&2
  journalctl -u einkd -u eink-frame -n 20 --no-pager >&2 || true
  if [[ -n "$OLD" && -z "${EINK_ROLLBACK:-}" ]]; then
    echo "rolling back to ${OLD:0:7}" >&2
    echo "$NEW" > "$STATE/bad"
    git -C "$REPO" checkout -q --force --detach "$OLD"
    EINK_ROLLBACK=1 exec "$REPO/device/deploy/apply.sh" "$NEW" "$OLD"
  fi
  exit 1
fi

echo "$NEW" > "$STATE/current"
[[ -n "${EINK_ROLLBACK:-}" ]] || rm -f "$STATE/bad"
echo "now at ${NEW:0:7}"
