"""Simulated Wi-Fi for development and tests (no hardware needed).

Networks:
  "Home WiFi"         WPA2, password "password123"        -> internet
  "Coffee Shop Guest" open, captive portal                -> signs in after
                       fake_portal_login_s, or POST /dev/portal-login
  "Office"            WPA2-Enterprise, alice / hunter2    -> internet
  "Neighbor 5G"       WPA3, password unknown to you       -> internet
  "Lab (no internet)" WPA2, password "labpass123"         -> no internet
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .base import NetworkBackend, WifiError, WifiNetwork


@dataclass
class _FakeAp:
    ssid: str
    security: str
    secret: Optional[Tuple[Optional[str], str]]  # (identity, password)
    signal: int
    channel: int
    internet: str  # "full" | "portal" | "none"
    hidden: bool = False


DEFAULT_APS = [
    _FakeAp("Home WiFi", "wpa-psk", (None, "password123"), 86, 6, "full"),
    _FakeAp("Coffee Shop Guest", "open", None, 71, 1, "portal"),
    _FakeAp("Office", "wpa-eap", ("alice", "hunter2"), 58, 36, "full"),
    _FakeAp("Neighbor 5G", "sae", (None, "not-your-network"), 34, 44, "full"),
    _FakeAp("Lab (no internet)", "wpa-psk", (None, "labpass123"), 45, 11, "none"),
    _FakeAp("Secret Lab", "wpa-psk", (None, "hiddenpass"), 40, 11, "full", hidden=True),
]


class FakeNetwork(NetworkBackend):
    shares_radio = True

    def __init__(self, cfg, aps: Optional[List[_FakeAp]] = None, connect_delay: float = 1.5):
        self._aps = list(aps or DEFAULT_APS)
        self._portal_login_s = cfg.fake_portal_login_s
        self._delay = connect_delay
        self._current: Optional[_FakeAp] = None
        self._portal_ok = False
        self._portal_deadline: Optional[float] = None
        self.hotspot: Optional[dict] = None
        self.saved: dict = {}
        self.connect_calls: List[dict] = []
        if cfg.fake_start_connected:
            self._current = self._find(cfg.fake_start_connected)

    def _find(self, ssid: str) -> Optional[_FakeAp]:
        return next((ap for ap in self._aps if ap.ssid == ssid), None)

    async def scan(self) -> List[WifiNetwork]:
        await asyncio.sleep(0.05)
        return [self._to_net(ap) for ap in self._aps if not ap.hidden]

    def _to_net(self, ap: _FakeAp) -> WifiNetwork:
        freq = 5000 + ap.channel * 5 if ap.channel > 14 else 2407 + ap.channel * 5
        return WifiNetwork(ap.ssid, ap.signal, ap.security, ap.channel, freq, ap is self._current)

    async def connect(self, ssid, password, identity, security, hidden, timeout) -> None:
        self.connect_calls.append(
            {"ssid": ssid, "password": password, "identity": identity, "security": security, "hidden": hidden}
        )
        await asyncio.sleep(self._delay)
        ap = self._find(ssid)
        if ap is None or (ap.hidden and not hidden):
            self._current = None
            raise WifiError("not_found")
        if ap.secret is not None:
            want_identity, want_password = ap.secret
            if password != want_password or (want_identity is not None and identity != want_identity):
                self._current = None
                raise WifiError("auth_failed")
        self._current = ap
        self.saved[ssid] = {"password": password, "identity": identity}
        self._portal_ok = False
        self._portal_deadline = time.monotonic() + self._portal_login_s if ap.internet == "portal" else None

    async def current(self) -> Optional[WifiNetwork]:
        return self._to_net(self._current) if self._current else None

    async def local_ips(self) -> List[str]:
        return ["192.168.1.50"] if self._current else []

    async def connectivity(self) -> Optional[str]:
        ap = self._current
        if ap is None:
            return "none"
        if ap.internet == "portal":
            if self._portal_deadline is not None and time.monotonic() >= self._portal_deadline:
                self._portal_ok = True
            return "full" if self._portal_ok else "portal"
        return ap.internet

    def portal_login(self) -> None:
        self._portal_ok = True

    def drop(self) -> None:
        """Simulate losing the Wi-Fi connection."""
        self._current = None

    async def start_hotspot(self, ssid, password, mode, channel) -> int:
        self.hotspot = {"ssid": ssid, "password": password, "mode": mode, "channel": channel}
        return channel

    async def stop_hotspot(self) -> None:
        self.hotspot = None

    async def forget_managed(self) -> None:
        self.saved.clear()
        self._current = None
