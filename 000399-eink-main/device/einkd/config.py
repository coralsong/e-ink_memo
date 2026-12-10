"""Configuration loading (TOML) with typed defaults."""

from __future__ import annotations

import dataclasses
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on older Pythons only
    import tomli as tomllib


@dataclass
class DeviceConfig:
    name_prefix: str = "Frame"
    model: str = "eink-frame"
    state_dir: str = "/var/lib/einkd"


@dataclass
class CloudConfig:
    # Convex HTTP actions URL (*.convex.site), which serves POST /device/checkin.
    base_url: str = "https://canny-marten-581.convex.site"
    # The website people use; links and QR codes on the screen point here.
    website_url: str = "https://eink-opal.vercel.app"
    checkin_interval_s: float = 60.0
    timeout_s: float = 10.0


@dataclass
class WifiConfig:
    # "nmcli" drives NetworkManager on the Pi; "fake" simulates networks for development.
    backend: str = "nmcli"
    interface: str = "wlan0"
    # "auto": use a second adapter (wlan1) if present, otherwise a virtual AP
    # interface (uap0) on the built-in radio.
    ap_interface: str = "auto"
    # "auto": random password generated once and shown on screen; "none": open hotspot.
    hotspot_password: str = "auto"
    hotspot_channel: int = 6
    hotspot_address: str = "10.42.0.1"
    # How long to wait at boot for NetworkManager to join a known network.
    boot_grace_s: float = 45.0
    connect_timeout_s: float = 45.0
    # After joining Wi-Fi, how long to wait for internet before deciding.
    connectivity_wait_s: float = 20.0
    # How long connectivity can be lost while online before re-entering setup.
    offline_grace_s: float = 120.0
    poll_interval_s: float = 5.0
    # Keep Bluetooth + hotspot up this long after success so clients see the result.
    setup_linger_s: float = 120.0
    # Fake backend only: seconds until the simulated captive portal "logs in".
    fake_portal_login_s: float = 20.0
    # Fake backend only: SSID the device starts associated with ("" = none).
    fake_start_connected: str = ""


@dataclass
class ConnectivityConfig:
    url: str = "http://connectivitycheck.gstatic.com/generate_204"
    expect_status: int = 204
    timeout_s: float = 5.0


@dataclass
class BleConfig:
    enabled: bool = True
    chunk_size: int = 160


@dataclass
class PortalConfig:
    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 80
    # Only accept API calls from hotspot clients (and localhost). Disable for dev.
    restrict_to_hotspot: bool = True
    # Origins allowed to call the local API cross-origin (dev simulator).
    cors_origins: List[str] = field(default_factory=list)


@dataclass
class DisplayConfig:
    # "none" | "png:<path>" | "waveshare:<module, e.g. epd2in13_V4>" | "inky"
    driver: str = "none"
    rotate: int = 0
    # Draw a "ready" screen when online + linked. Off by default: scripts/eink-frame.py
    # owns the panel then (einkd hands it back through the hold file below).
    show_idle_screen: bool = False
    # Inky colour saturation (Spectra 6 / Impression panels).
    saturation: float = 0.5
    # While this file exists einkd owns the panel and eink-frame.py must not draw.
    hold_file: str = "/run/einkd/hold"
    # flock()ed around every panel refresh by both programs.
    lock_file: str = "/run/einkd/panel.lock"


@dataclass
class Config:
    device: DeviceConfig = field(default_factory=DeviceConfig)
    cloud: CloudConfig = field(default_factory=CloudConfig)
    wifi: WifiConfig = field(default_factory=WifiConfig)
    connectivity: ConnectivityConfig = field(default_factory=ConnectivityConfig)
    ble: BleConfig = field(default_factory=BleConfig)
    portal: PortalConfig = field(default_factory=PortalConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)


def _apply(section_obj: Any, values: dict, section_name: str) -> None:
    known = {f.name: f for f in dataclasses.fields(section_obj)}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"unknown config key [{section_name}].{key}")
        current = getattr(section_obj, key)
        if isinstance(current, bool) and not isinstance(value, bool):
            raise ValueError(f"[{section_name}].{key} must be true/false")
        if isinstance(current, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        setattr(section_obj, key, value)


def load_config(path: Optional[str]) -> Config:
    cfg = Config()
    if not path:
        return cfg
    data = tomllib.loads(Path(path).read_text())
    for section, values in data.items():
        if not hasattr(cfg, section) or not isinstance(values, dict):
            raise ValueError(f"unknown config section [{section}]")
        _apply(getattr(cfg, section), values, section)
    return cfg
