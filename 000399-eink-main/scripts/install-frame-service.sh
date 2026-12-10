#!/usr/bin/env bash
# Run on the Raspberry Pi with sudo, from a copy of this repository:
#   sudo bash scripts/install-frame-service.sh [convex-site-url] [interval-seconds]
# Installs and starts eink-frame.service, which runs at boot as the invoking user.
set -euo pipefail
if [[ $EUID -ne 0 || -z "${SUDO_USER:-}" ]]; then
  echo "Run: sudo bash $0 [convex-site-url] [interval-seconds]" >&2
  exit 1
fi
url="${1:-https://canny-marten-581.convex.site}"
interval="${2:-60}"
home="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
python="$home/.virtualenvs/pimoroni/bin/python"
script="$(cd "$(dirname "$0")" && pwd)/eink-frame.py"
if [[ ! -x "$python" ]]; then
  echo "Missing $python. Create the virtual environment first (see README)." >&2
  exit 1
fi

cat > /etc/systemd/system/eink-frame.service <<UNIT
[Unit]
Description=Show the newest posted drawing on the Inky Impression
Wants=network-online.target
After=network-online.target

[Service]
User=$SUDO_USER
Environment=EINK_URL=$url
Environment=EINK_INTERVAL=$interval
Environment=PYTHONUNBUFFERED=1
ExecStart=$python $script
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now eink-frame.service
echo "Installed. Follow the log with: journalctl -u eink-frame -f"
