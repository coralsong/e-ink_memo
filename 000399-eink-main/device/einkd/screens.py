"""What the e-ink screen should show for a given status.

Kept deliberately minimal: a QR code and a few words. Everything else happens on
the phone, on the page that opens after scanning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass(frozen=True)
class Screen:
    title: str
    lines: List[str] = field(default_factory=list)
    qr: Optional[str] = None

    def key(self) -> tuple:
        return (self.title, tuple(self.lines), self.qr)


def wifi_qr(ssid: str, password: Optional[str]) -> str:
    """Standard Wi-Fi join QR code (iOS/Android cameras understand it)."""

    def esc(s: str) -> str:
        return "".join("\\" + ch if ch in '\\;,:"' else ch for ch in s)

    if password:
        return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;"
    return f"WIFI:T:nopass;S:{esc(ssid)};;"


def build_screen(status: dict, show_idle: bool = False) -> Optional[Screen]:
    state = status["state"]
    hs = status["hotspot"]
    join = wifi_qr(hs["ssid"], hs.get("password"))

    if state == "setup":
        # Scanning joins the frame's hotspot; the phone then opens the setup page itself.
        return Screen("Connect to Wi-Fi", qr=join)
    if state == "portal":
        # Scanning joins the hotspot, which forwards to the network's own sign-in page.
        return Screen("Sign in to Wi-Fi", qr=join)
    if state == "connecting":
        return Screen("Connecting...")
    if state == "online" and show_idle:
        return Screen(status["device"]["name"], [status["wifi"].get("ssid") or "Connected"])
    # starting / online: leave the panel to eink-frame.py (no refresh spent here).
    return None
