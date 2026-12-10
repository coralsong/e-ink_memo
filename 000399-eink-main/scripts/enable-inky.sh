#!/usr/bin/env bash
# Run on the Raspberry Pi with sudo. Does not reboot automatically.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then
  echo "Run: sudo bash $0" >&2
  exit 1
fi
config=/boot/firmware/config.txt
backup="${config}.pre-inky-$(date +%Y%m%d-%H%M%S)"
cp -p "$config" "$backup"
raspi-config nonint do_i2c 0
raspi-config nonint do_spi 0
# Keep the panel driver in control of its chip-select GPIO.
if ! grep -qxF 'dtoverlay=spi0-0cs' "$config"; then
  printf '\n[all]\n# Inky Impression\ndtoverlay=spi0-0cs\n' >> "$config"
fi
echo "Interfaces enabled. Backup: $backup"
echo 'Reboot the Pi, then run the display-check.py script.'
