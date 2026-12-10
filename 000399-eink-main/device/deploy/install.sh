#!/usr/bin/env bash
# Install einkd (Wi-Fi setup over Bluetooth / hotspot) on Raspberry Pi OS Bookworm
# or newer, which uses NetworkManager. Run scripts/enable-inky.sh first for an Inky panel.
#
#   sudo ./deploy/install.sh [--server https://<deployment>.convex.site] [--website https://...]
#                            [--display inky|waveshare:<module>|none] [--country US]
#                            [--skip-apt]
#
# Re-running is safe: it upgrades the code and keeps /etc/einkd/config.toml.
set -euo pipefail

SERVER=""
WEBSITE=""
DISPLAY_DRIVER="inky"
COUNTRY=""
SKIP_APT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --server) SERVER="$2"; shift 2 ;;
    --website) WEBSITE="$2"; shift 2 ;;
    --display) DISPLAY_DRIVER="$2"; shift 2 ;;
    --country) COUNTRY="$2"; shift 2 ;;
    --skip-apt) SKIP_APT=1; shift ;;  # auto-updates: packages are already installed
    *) echo "unknown option $1" >&2; exit 1 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"

if ! systemctl is-active --quiet NetworkManager; then
  echo "NetworkManager isn't running. einkd needs Raspberry Pi OS Bookworm or newer." >&2
  exit 1
fi

if [[ $SKIP_APT -eq 0 ]]; then
  echo "==> packages"
  apt-get update -qq
  apt-get install -y -qq git python3-venv python3-pip python3-dev iw bluez fonts-dejavu-core \
    libopenjp2-7 libjpeg-dev zlib1g-dev hostapd dnsmasq-base nftables >/dev/null
  # einkd runs hostapd itself, only while setup needs the hotspot.
  systemctl disable --now hostapd >/dev/null 2>&1 || true
  systemctl mask hostapd >/dev/null 2>&1 || true

  if [[ "$DISPLAY_DRIVER" == waveshare:* ]]; then
    echo "==> Waveshare display support (SPI + GPIO)"
    apt-get install -y -qq python3-spidev python3-gpiozero python3-lgpio >/dev/null || true
    raspi-config nonint do_spi 0 || true
  fi
fi

echo "==> radios"
rfkill unblock wifi || true
rfkill unblock bluetooth || true
[[ -n "$COUNTRY" ]] && raspi-config nonint do_wifi_country "$COUNTRY" || true

echo "==> python env in /opt/einkd"
mkdir -p /opt/einkd
# System site packages so apt-installed spidev/gpio libraries are visible.
[[ -d /opt/einkd/venv ]] || python3 -m venv --system-site-packages /opt/einkd/venv
/opt/einkd/venv/bin/pip install -q --upgrade pip
# pip builds in-tree; a stale build/ from an earlier run can ship old files.
rm -rf "$SRC/build" "$SRC"/*.egg-info
/opt/einkd/venv/bin/pip install -q "$SRC[ble]"
if [[ "$DISPLAY_DRIVER" == waveshare:* ]]; then
  /opt/einkd/venv/bin/pip install -q \
    "waveshare-epd @ git+https://github.com/waveshareteam/e-Paper.git#subdirectory=RaspberryPi_JetsonNano/python"
elif [[ "$DISPLAY_DRIVER" == inky ]]; then
  /opt/einkd/venv/bin/pip install -q "$SRC[inky]" "inky==2.6.0"
fi

echo "==> config"
mkdir -p /etc/einkd /var/lib/einkd
chmod 700 /var/lib/einkd
if [[ ! -f /etc/einkd/config.toml ]]; then
  cp "$SRC/config.example.toml" /etc/einkd/config.toml
  [[ -n "$SERVER" ]] && sed -i "s|^base_url = .*|base_url = \"$SERVER\"|" /etc/einkd/config.toml
  [[ -n "$WEBSITE" ]] && sed -i "s|^website_url = .*|website_url = \"$WEBSITE\"|" /etc/einkd/config.toml
  [[ -n "$DISPLAY_DRIVER" ]] && sed -i "s|^driver = .*|driver = \"$DISPLAY_DRIVER\"|" /etc/einkd/config.toml
  echo "    wrote /etc/einkd/config.toml"
else
  echo "    keeping existing /etc/einkd/config.toml"
fi

echo "==> service"
install -m 644 "$SRC/deploy/einkd.service" /etc/systemd/system/einkd.service
systemctl daemon-reload
systemctl enable einkd >/dev/null
systemctl restart einkd

/opt/einkd/venv/bin/python -m einkd info --config /etc/einkd/config.toml
echo
echo "Done. Logs: journalctl -u einkd -f"
