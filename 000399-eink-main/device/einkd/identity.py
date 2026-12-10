"""Persistent device identity: id, secret, hotspot password."""

from __future__ import annotations

import json
import os
import re
import secrets
import uuid
from pathlib import Path
from typing import Optional

HOTSPOT_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="ignore")
    except OSError:
        return ""


def hardware_id() -> Optional[str]:
    """Raspberry Pi serial, falling back to the systemd machine id."""
    serial = _read("/proc/device-tree/serial-number").strip("\x00\n ")
    if not serial:
        m = re.search(r"^Serial\s*:\s*([0-9a-fA-F]+)", _read("/proc/cpuinfo"), re.M)
        serial = m.group(1) if m else ""
    serial = serial.lower().lstrip("0")
    if serial:
        return serial.rjust(8, "0")
    machine_id = _read("/etc/machine-id").strip()
    return machine_id[:16] or None


def random_code(alphabet: str, length: int) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


class Identity:
    def __init__(self, state_dir: str, name_prefix: str, hotspot_password_mode: str = "auto"):
        self._dir = Path(state_dir)
        self._path = self._dir / "state.json"
        self._prefix = name_prefix
        self._data: dict = {}
        self._load()
        changed = False
        if not self._data.get("device_id"):
            self._data["device_id"] = hardware_id() or uuid.uuid4().hex[:16]
            changed = True
        if not self._data.get("secret"):
            self._data["secret"] = secrets.token_hex(32)
            changed = True
        if hotspot_password_mode == "auto":
            if not self._data.get("hotspot_password"):
                self._data["hotspot_password"] = random_code(HOTSPOT_ALPHABET, 8)
                changed = True
            self.hotspot_password: Optional[str] = self._data["hotspot_password"]
        elif hotspot_password_mode == "none":
            self.hotspot_password = None
        else:
            if len(hotspot_password_mode) < 8:
                raise ValueError("wifi.hotspot_password must be 'auto', 'none' or at least 8 characters")
            self.hotspot_password = hotspot_password_mode
        if changed:
            self.save()

    def _load(self) -> None:
        try:
            self._data = json.loads(self._path.read_text())
        except (OSError, ValueError):
            self._data = {}

    def save(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self._path)

    @property
    def device_id(self) -> str:
        return self._data["device_id"]

    @property
    def secret(self) -> str:
        return self._data["secret"]

    @property
    def short_id(self) -> str:
        return self.device_id[-4:].upper()

    @property
    def default_name(self) -> str:
        return f"{self._prefix} {self.short_id}"

    @property
    def ble_name(self) -> str:
        return f"{self._prefix}-{self.short_id}"

    @property
    def hotspot_ssid(self) -> str:
        return f"{self._prefix}-{self.short_id}"

    @property
    def claimed(self) -> Optional[bool]:
        return self._data.get("claimed")

    @property
    def name(self) -> Optional[str]:
        return self._data.get("name")

    def set_cloud_state(self, claimed: bool, name: Optional[str]) -> None:
        if self._data.get("claimed") == claimed and self._data.get("name") == name:
            return
        self._data["claimed"] = claimed
        self._data["name"] = name
        self.save()

    def reset(self) -> None:
        for key in ("claimed", "name"):
            self._data.pop(key, None)
        self.save()
