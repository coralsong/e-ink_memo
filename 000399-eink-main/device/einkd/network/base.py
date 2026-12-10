"""Network backend interface."""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import List, Optional

SECURITY_TYPES = ("open", "wpa-psk", "sae", "wpa-eap", "wep", "owe")

ERROR_MESSAGES = {
    "auth_failed": "The network rejected the password (or username).",
    "not_found": "The network couldn't be found. Move the device closer or check the name.",
    "timeout": "Timed out while connecting to the network.",
    "no_ip": "Joined the network but didn't get an IP address.",
    "unsupported": "This kind of Wi-Fi security isn't supported.",
    "failed": "Couldn't connect to the network.",
}


class WifiError(Exception):
    def __init__(self, code: str, message: Optional[str] = None, detail: str = ""):
        self.code = code
        self.message = message or ERROR_MESSAGES.get(code, ERROR_MESSAGES["failed"])
        self.detail = detail
        super().__init__(f"{code}: {self.message} {detail}".strip())

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


@dataclass
class WifiNetwork:
    ssid: str
    signal: int  # 0-100
    security: str  # one of SECURITY_TYPES
    channel: int = 0
    frequency: int = 0  # MHz
    in_use: bool = False

    @property
    def band(self) -> str:
        if self.frequency >= 5925:
            return "6"
        if self.frequency >= 4900:
            return "5"
        return "2.4"

    def to_dict(self) -> dict:
        return {
            "ssid": self.ssid,
            "signal": self.signal,
            "security": self.security,
            "channel": self.channel,
            "band": self.band,
            "in_use": self.in_use,
        }


def normalize_security(nm_security: str) -> str:
    """Map NetworkManager's SECURITY column (e.g. "WPA1 WPA2", "WPA2 802.1X") to a type."""
    s = (nm_security or "").upper().strip()
    if s in ("", "--"):
        return "open"
    if "802.1X" in s:
        return "wpa-eap"
    if "OWE" in s:
        return "owe"
    if "WPA3" in s and "WPA2" not in s and "WPA1" not in s:
        return "sae"
    if "WPA" in s:
        return "wpa-psk"
    if "WEP" in s:
        return "wep"
    return "wpa-psk"


class NetworkBackend(abc.ABC):
    #: True when the hotspot and the Wi-Fi client share one radio, which forces
    #: them onto the same channel and means the hotspot drops while connecting.
    shares_radio: bool = True

    @abc.abstractmethod
    async def scan(self) -> List[WifiNetwork]: ...

    @abc.abstractmethod
    async def connect(
        self,
        ssid: str,
        password: Optional[str],
        identity: Optional[str],
        security: str,
        hidden: bool,
        timeout: float,
    ) -> None:
        """Join a network and save it for autoconnect. Raises WifiError."""

    @abc.abstractmethod
    async def current(self) -> Optional[WifiNetwork]:
        """The network the Wi-Fi client is associated with, if any."""

    @abc.abstractmethod
    async def local_ips(self) -> List[str]: ...

    @abc.abstractmethod
    async def start_hotspot(self, ssid: str, password: Optional[str], mode: str, channel: int) -> int:
        """Start (or restart) the setup hotspot. mode is "setup" (all DNS points at
        the device, so phones show the setup page) or "passthrough" (NAT to the
        upstream network, so phones see its captive portal). Returns the channel."""

    @abc.abstractmethod
    async def stop_hotspot(self) -> None: ...

    @abc.abstractmethod
    async def forget_managed(self) -> None:
        """Delete every Wi-Fi profile this daemon created."""

    async def cleanup(self) -> None:
        """Undo anything a previous run left behind (called once at startup)."""
        return None

    async def connectivity(self) -> Optional[str]:
        """Backend-native connectivity ("full" | "portal" | "none"), or None to use HTTP checks."""
        return None
