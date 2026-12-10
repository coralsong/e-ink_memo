#!/usr/bin/env bash
# One-time setup: make this Pi follow origin/main automatically (see eink-update.timer).
#
#   ssh-keygen -t ed25519 -N "" -C "eink-update $(hostname)" -f ~/eink-deploy-key
#   # add ~/eink-deploy-key.pub to the GitHub repo as a read-only deploy key
#   sudo ./deploy/setup-autoupdate.sh ~/eink-deploy-key
#
# Moves the key to /etc/eink-update (root only), clones the repo to /opt/eink/repo,
# installs the timer and applies the current main right away.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
KEY="${1:?usage: setup-autoupdate.sh <deploy key>}"
URL="${EINK_REPO_URL:-git@github.com:confusionlab/000399-eink.git}"
REPO=/opt/eink/repo
CONF=/etc/eink-update

command -v git >/dev/null || { apt-get update -qq && apt-get install -y -qq git >/dev/null; }

install -d -m 700 "$CONF"
if [[ -f "$KEY" ]]; then
  install -m 600 "$KEY" "$CONF/deploy_key"
  rm -f "$KEY" "$KEY.pub"
fi
[[ -f "$CONF/deploy_key" ]] || { echo "no deploy key at $KEY or $CONF/deploy_key" >&2; exit 1; }
SSH="ssh -i $CONF/deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$CONF/known_hosts"

if [[ ! -d "$REPO/.git" ]]; then
  mkdir -p "$(dirname "$REPO")"
  git -c core.sshCommand="$SSH" clone -q --depth 1 --branch main "$URL" "$REPO"
fi
git -C "$REPO" config core.sshCommand "$SSH"
git -C "$REPO" config advice.detachedHead false

"$REPO/device/deploy/update.sh" --force
systemctl enable --now eink-update.timer
echo
echo "Auto-updates on. Logs: journalctl -u eink-update"
