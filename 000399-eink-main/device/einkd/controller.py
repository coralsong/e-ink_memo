"""Provisioning state machine.

  starting --(known Wi-Fi has internet)--------------------------> online
     |                                                                ^
     +--(no internet after boot grace)--> setup --connect--> connecting
                                            ^                    |  |
                                            +---(wrong password)-+  |
                                                                    v
                         portal (hotspot NATs phones through so they can
                                 complete the network's web sign-in)
                                 --(internet detected)--> online

In setup/portal the device advertises over Bluetooth and runs its own hotspot.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from . import __version__
from .cloud import CloudError
from .network.base import SECURITY_TYPES, WifiError, WifiNetwork

log = logging.getLogger(__name__)

STARTING, SETUP, CONNECTING, PORTAL, ONLINE = "starting", "setup", "connecting", "portal", "online"


class RpcError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Controller:
    def __init__(self, cfg, net, connectivity, cloud, identity, clock: Callable[[], float] = time.monotonic):
        self._cfg = cfg
        self._net = net
        self._connectivity = connectivity
        self._cloud_client = cloud
        self._identity = identity
        self._clock = clock
        self._listeners: List[Callable[[dict], Any]] = []
        self._ble = None
        self._stop = asyncio.Event()

        self._state = STARTING
        self._wifi: Dict[str, Any] = {"ssid": None, "connected": False, "channel": 0, "signal": 0}
        self._attempt: Optional[dict] = None
        self._attempt_seq = 0
        self._portal: Optional[dict] = None
        self._hotspot: Dict[str, Any] = {
            "active": False,
            "mode": None,
            "channel": 0,
            "ssid": identity.hotspot_ssid,
            "password": identity.hotspot_password,
            "address": cfg.wifi.hotspot_address,
            "error": None,
        }
        self._ble_state: Dict[str, Any] = {"active": False, "name": identity.ble_name, "error": None}
        self._cloud: Dict[str, Any] = {
            "claimed": identity.claimed,
            "name": identity.name,
            "error": None,
            "pairing_error": None,
        }
        self._pairing_token: Optional[str] = None
        # Set when someone configured Wi-Fi from right next to the frame (its hotspot
        # page or Bluetooth); the next check-ins ask the server to add it to the site.
        self._local_setup = False
        self._connect_task: Optional[asyncio.Task] = None
        self._linger_until: Optional[float] = None
        self._offline_since: Optional[float] = None
        # Set by start_setup(): stay in setup until then even if internet works (Ethernet).
        self._setup_until: Optional[float] = None
        self._last_checkin = float("-inf")
        self._scan_cache: List[WifiNetwork] = []
        self._scan_at = float("-inf")
        self._scan_lock = asyncio.Lock()
        self._transition = asyncio.Lock()

    # ----- wiring ----------------------------------------------------------------

    def set_ble(self, ble) -> None:
        self._ble = ble

    def add_listener(self, cb: Callable[[dict], Any]) -> None:
        self._listeners.append(cb)

    @property
    def state(self) -> str:
        return self._state

    def status(self) -> dict:
        return copy.deepcopy(
            {
                "state": self._state,
                "device": {
                    "id": self._identity.device_id,
                    "short_id": self._identity.short_id,
                    "name": self._cloud["name"] or self._identity.default_name,
                    "fw": __version__,
                },
                "wifi": self._wifi,
                "attempt": self._attempt,
                "portal": self._portal,
                "hotspot": self._hotspot,
                "ble": self._ble_state,
                "cloud": self._cloud,
                "site": self._cfg.cloud.website_url,
            }
        )

    def info(self) -> dict:
        return {
            "protocol": 1,
            "device_id": self._identity.device_id,
            "short_id": self._identity.short_id,
            "name": self._cloud["name"] or self._identity.default_name,
            "model": self._cfg.device.model,
            "fw": __version__,
            "capabilities": {"enterprise": True, "hidden": True, "security": list(SECURITY_TYPES[:5])},
            "status": self.status(),
        }

    def _emit(self) -> None:
        snapshot = self.status()
        for cb in list(self._listeners):
            try:
                res = cb(snapshot)
                if asyncio.iscoroutine(res):
                    asyncio.ensure_future(res)
            except Exception:
                log.exception("status listener failed")

    def _set_state(self, state: str) -> None:
        if state != self._state:
            log.info("state %s -> %s", self._state, state)
        self._state = state
        self._emit()

    # ----- main loop ---------------------------------------------------------------

    async def run(self) -> None:
        try:
            await self._net.cleanup()
        except Exception:
            log.exception("network cleanup failed")
        await self._boot()
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._cfg.wifi.poll_interval_s)
            except asyncio.TimeoutError:
                pass
            if self._stop.is_set():
                break
            try:
                await self.tick()
            except Exception:
                log.exception("tick failed")

    async def stop(self) -> None:
        self._stop.set()
        if self._connect_task:
            self._connect_task.cancel()
        await self._teardown_setup()

    async def _boot(self) -> None:
        self._set_state(STARTING)
        deadline = self._clock() + self._cfg.wifi.boot_grace_s
        while True:
            c = await self._connectivity.check()
            if c == "full":
                await self._refresh_wifi()
                async with self._transition:
                    await self._enter_online(from_setup=False)
                return
            if self._clock() >= deadline or self._stop.is_set():
                break
            await asyncio.sleep(min(3.0, max(0.1, deadline - self._clock())))
        await self._refresh_wifi()
        async with self._transition:
            if self._wifi["connected"]:
                await self._enter_portal(detected=c == "portal")
            else:
                await self._enter_setup()

    async def tick(self) -> None:
        if self._state in (CONNECTING, STARTING):
            return
        c = await self._connectivity.check()
        await self._refresh_wifi()
        async with self._transition:
            if self._state == ONLINE:
                if c == "full":
                    self._offline_since = None
                    await self._checkin()
                    if self._linger_until is not None and self._clock() >= self._linger_until:
                        self._linger_until = None
                        await self._teardown_setup()
                    return
                if self._offline_since is None:
                    self._offline_since = self._clock()
                if self._clock() - self._offline_since >= self._cfg.wifi.offline_grace_s:
                    log.warning("offline for %.0fs, re-entering setup", self._clock() - self._offline_since)
                    if self._wifi["connected"]:
                        await self._enter_portal(detected=c == "portal")
                    else:
                        await self._enter_setup()
            elif self._state in (SETUP, PORTAL):
                if self._setup_until is not None and self._clock() < self._setup_until:
                    return  # setup was started by hand; leave it up until it times out
                if c == "full":
                    await self._enter_online(from_setup=True)
                elif self._state == SETUP and self._wifi["connected"] and c == "portal":
                    await self._enter_portal(detected=True)
                elif self._state == PORTAL and not self._wifi["connected"]:
                    await self._enter_setup()
                elif self._state == PORTAL:
                    await self._ensure_hotspot("passthrough")  # follow channel changes

    # ----- transitions ---------------------------------------------------------------

    async def _enter_setup(self) -> None:
        self._portal = None
        self._linger_until = None
        self._set_state(SETUP)
        await self._start_ble()
        await self._ensure_hotspot("setup")

    async def _enter_portal(self, detected: bool) -> None:
        self._portal = {"detected": detected, "ssid": self._wifi["ssid"]}
        self._linger_until = None
        self._set_state(PORTAL)
        await self._start_ble()
        await self._ensure_hotspot("passthrough")

    async def _enter_online(self, from_setup: bool) -> None:
        self._setup_until = None
        self._portal = None
        self._offline_since = None
        self._set_state(ONLINE)
        if from_setup and (self._hotspot["active"] or self._ble_state["active"]):
            # Linger so the phone/browser sees the result; the hotspot keeps
            # NAT-ing so a phone joined to it has internet meanwhile.
            self._linger_until = self._clock() + self._cfg.wifi.setup_linger_s
            if self._hotspot["active"]:
                await self._ensure_hotspot("passthrough")
        else:
            self._linger_until = None
            await self._teardown_setup()
        await self._checkin(force=True)

    async def _teardown_setup(self) -> None:
        await self._stop_ble()
        if self._hotspot["active"]:
            try:
                await self._net.stop_hotspot()
            except Exception as e:
                log.warning("stopping hotspot failed: %s", e)
            self._hotspot.update(active=False, mode=None)
            self._emit()

    # ----- radio helpers -------------------------------------------------------------

    async def _refresh_wifi(self) -> None:
        try:
            cur = await self._net.current()
        except Exception as e:
            log.warning("reading Wi-Fi state failed: %s", e)
            cur = None
        wifi = {
            "ssid": cur.ssid if cur else None,
            "connected": cur is not None,
            "channel": cur.channel if cur else 0,
            "signal": cur.signal if cur else 0,
        }
        if wifi != self._wifi:
            self._wifi = wifi
            self._emit()

    def _hotspot_channel(self, mode: str) -> int:
        # Passthrough shares the radio with the client connection, so it must use its channel.
        # Setup takes the whole radio, so it uses the configured (2.4 GHz) channel.
        if mode == "passthrough" and self._net.shares_radio and self._wifi["connected"] and self._wifi["channel"]:
            return self._wifi["channel"]
        return self._cfg.wifi.hotspot_channel

    async def _ensure_hotspot(self, mode: str) -> None:
        channel = self._hotspot_channel(mode)
        h = self._hotspot
        if h["active"] and h["mode"] == mode and h["channel"] == channel:
            return
        try:
            used = await self._net.start_hotspot(h["ssid"], h["password"], mode, channel)
            h.update(active=True, mode=mode, channel=used, error=None)
        except Exception as e:
            log.error("hotspot (%s, ch %s) failed: %s", mode, channel, e)
            h.update(active=False, mode=None, channel=0, error=str(e))
        self._emit()

    async def _start_ble(self) -> None:
        if self._ble is None or self._ble_state["active"]:
            return
        try:
            await self._ble.start()
            self._ble_state.update(active=True, error=None)
        except Exception as e:
            log.error("Bluetooth failed to start: %s", e)
            self._ble_state.update(active=False, error=str(e))
        self._emit()

    async def _stop_ble(self) -> None:
        if self._ble is None or not self._ble_state["active"]:
            return
        try:
            await self._ble.stop()
        except Exception as e:
            log.warning("Bluetooth stop failed: %s", e)
        self._ble_state.update(active=False)
        self._emit()

    # ----- commands (from Bluetooth / local portal) ----------------------------------

    async def start_setup(self, minutes: float = 10.0) -> None:
        """Show the setup QR code and hotspot now, even when online (run on the Pi itself)."""
        async with self._transition:
            self._setup_until = self._clock() + max(1.0, min(minutes, 60.0)) * 60
            if self._state != SETUP:
                await self._enter_setup()

    async def scan(self, refresh: bool = False) -> List[WifiNetwork]:
        async with self._scan_lock:
            if refresh or self._clock() - self._scan_at > 10:
                try:
                    self._scan_cache = await self._net.scan()
                    self._scan_at = self._clock()
                except Exception as e:
                    log.warning("scan failed: %s", e)
                    if not self._scan_cache:
                        raise RpcError("scan_failed", "Couldn't scan for networks. Try again.")
            return list(self._scan_cache[:30])

    async def connect(
        self,
        ssid: Any,
        password: Any = None,
        identity: Any = None,
        security: Any = None,
        hidden: Any = False,
        pairing_token: Any = None,
    ) -> dict:
        if not isinstance(ssid, str) or not ssid or len(ssid.encode("utf-8")) > 32:
            raise RpcError("invalid_params", "Network name must be 1-32 bytes.")
        for value, label in ((password, "password"), (identity, "username"), (pairing_token, "pairing token")):
            if value is not None and (not isinstance(value, str) or len(value) > 256):
                raise RpcError("invalid_params", f"Invalid {label}.")
        password = password or None
        identity = identity or None
        if security is None:
            known = next((n for n in self._scan_cache if n.ssid == ssid), None)
            if known:
                security = known.security
            elif identity:
                security = "wpa-eap"
            else:
                security = "wpa-psk" if password else "open"
        if security not in SECURITY_TYPES:
            raise RpcError("invalid_params", f"Unknown security type {security!r}.")
        if security == "wep":
            raise RpcError("unsupported", "WEP networks aren't supported.")
        if security in ("wpa-psk", "sae"):
            if not password or not (8 <= len(password) <= 63 or (len(password) == 64 and _is_hex(password))):
                raise RpcError("invalid_password", "Wi-Fi passwords are 8-63 characters.")
        if security == "wpa-eap" and (not identity or not password):
            raise RpcError("invalid_password", "This network needs a username and password.")
        # Under the transition lock: a connect that arrives while the hotspot is still
        # (re)starting waits for it, so _do_connect sees it and frees the radio first.
        async with self._transition:
            if self._state == CONNECTING:
                raise RpcError("busy", "Already connecting. Wait for the current attempt to finish.")
            if pairing_token:
                self._pairing_token = pairing_token
            self._local_setup = True
            self._attempt_seq += 1
            self._attempt = {"id": self._attempt_seq, "ssid": ssid, "result": "pending", "error": None}
            self._linger_until = None
            self._set_state(CONNECTING)
            self._connect_task = asyncio.ensure_future(
                self._do_connect(ssid, password, identity, security, bool(hidden))
            )
            return {"attempt": self._attempt_seq}

    async def _do_connect(self, ssid, password, identity, security, hidden) -> None:
        attempt = self._attempt
        try:
            if self._net.shares_radio and self._hotspot["active"]:
                # One radio can't scan/associate on another channel while serving the hotspot.
                await self._net.stop_hotspot()
                self._hotspot.update(active=False, mode=None)
                self._emit()
            try:
                await self._net.connect(ssid, password, identity, security, hidden, self._cfg.wifi.connect_timeout_s)
            except WifiError as e:
                attempt.update(result="failed", error=e.to_dict())
                async with self._transition:
                    await self._refresh_wifi()
                    await self._enter_setup()
                return
            await self._refresh_wifi()
            c = await self._wait_connectivity(self._cfg.wifi.connectivity_wait_s)
            attempt.update(result="connected")
            async with self._transition:
                if c == "full":
                    await self._enter_online(from_setup=True)
                else:
                    await self._enter_portal(detected=c == "portal")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("connect failed")
            attempt.update(result="failed", error={"code": "failed", "message": str(e) or "Connection failed."})
            async with self._transition:
                await self._enter_setup()

    async def _wait_connectivity(self, timeout: float) -> str:
        deadline = self._clock() + timeout
        c = "none"
        while True:
            c = await self._connectivity.check()
            if c in ("full", "portal") or self._clock() >= deadline:
                return c
            await asyncio.sleep(2)

    # ----- cloud -----------------------------------------------------------------------

    async def _checkin(self, force: bool = False) -> None:
        if not force and self._clock() - self._last_checkin < self._cfg.cloud.checkin_interval_s:
            return
        self._last_checkin = self._clock()
        try:
            local_ips = await self._net.local_ips()
        except Exception:
            local_ips = []
        body: Dict[str, Any] = {
            "device_id": self._identity.device_id,
            "name_hint": self._identity.default_name,
            "model": self._cfg.device.model,
            "fw": __version__,
            "network": {"ssid": self._wifi["ssid"], "signal": self._wifi["signal"], "local_ips": local_ips},
        }
        if self._local_setup and self._cloud["claimed"] is not True:
            body["local_setup"] = True
        token = self._pairing_token
        if token:
            body["pairing_token"] = token
        try:
            resp = await self._cloud_client.checkin(body)
        except CloudError as e:
            log.warning("checkin failed: %s", e)
            self._cloud["error"] = str(e)
            if e.code == "device_secret_mismatch":
                self._cloud["claimed"] = None
            self._emit()
            return
        if token and self._pairing_token == token:
            self._pairing_token = None
        claimed = bool(resp.get("claimed"))
        name = resp.get("name") or None
        self._identity.set_cloud_state(claimed, name)
        self._cloud.update(
            claimed=claimed,
            name=name,
            error=None,
            pairing_error=resp.get("pairing_error") if token else self._cloud.get("pairing_error"),
        )
        if claimed:
            self._cloud["pairing_error"] = None
            self._local_setup = False
        self._emit()


def _is_hex(s: str) -> bool:
    try:
        int(s, 16)
        return True
    except ValueError:
        return False
