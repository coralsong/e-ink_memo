"""NetworkManager backend (Raspberry Pi OS Bookworm and newer).

Wi-Fi profiles are written as NetworkManager keyfiles (mode 0600) and then
activated with nmcli, so passwords never appear on a command line.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Awaitable, Callable, List, Optional, Sequence, Tuple

from .base import NetworkBackend, WifiError, WifiNetwork, normalize_security
from .hostap import AccessPoint

log = logging.getLogger(__name__)

Result = Tuple[int, str, str]
Runner = Callable[[Sequence[str], float], Awaitable[Result]]

PROFILE_PREFIX = "einkd-"
HOTSPOT_NAME = "einkd-hotspot"
DNS_HIJACK_FILE = "einkd-captive.conf"


async def run_cmd(args: Sequence[str], timeout: float = 60.0) -> Result:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", "command timed out"
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def split_terse(line: str) -> List[str]:
    """Split one line of `nmcli -t` output (':' separated, '\\:' and '\\\\' escaped)."""
    fields, cur, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    fields.append("".join(cur))
    return fields


def _int(value: str) -> int:
    m = re.match(r"\s*(-?\d+)", value or "")
    return int(m.group(1)) if m else 0


SCAN_FIELDS = "IN-USE,SSID,CHAN,FREQ,SIGNAL,SECURITY"


def parse_scan(output: str, exclude: Sequence[str] = ()) -> List[WifiNetwork]:
    best: dict = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = split_terse(line)
        if len(parts) < 6:
            continue
        in_use, ssid, chan, freq, signal, security = parts[:6]
        if not ssid or ssid in exclude:
            continue  # hidden networks have no SSID; skip our own hotspot
        net = WifiNetwork(
            ssid=ssid,
            signal=_int(signal),
            security=normalize_security(security),
            channel=_int(chan),
            frequency=_int(freq),
            in_use=in_use.strip() == "*",
        )
        prev = best.get(ssid)
        if prev is None or net.in_use or (not prev.in_use and net.signal > prev.signal):
            best[ssid] = net
    return sorted(best.values(), key=lambda n: (not n.in_use, -n.signal))


def classify_nm_error(rc: int, text: str) -> str:
    t = text.lower()
    if "secrets were required" in t or "no secrets" in t or "802.1x" in t or "authentication" in t:
        return "auth_failed"
    if "no network with ssid" in t or "could not be found" in t or "not found" in t and "network" in t:
        return "not_found"
    if "ip configuration" in t or "dhcp" in t:
        return "no_ip"
    if rc in (3, 124) or "timeout" in t or "timed out" in t:
        return "timeout"
    return "failed"


def _kf_escape(value: str) -> str:
    """Escape a value for a GLib keyfile string."""
    return (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
        .replace(" ", "\\s")
    )


def build_keyfile(
    conn_uuid: str,
    ssid: str,
    password: Optional[str],
    identity: Optional[str],
    security: str,
    hidden: bool,
    interface: str,
) -> str:
    # SSIDs are written as a byte list so any characters survive unchanged.
    ssid_bytes = "".join(f"{b};" for b in ssid.encode("utf-8"))
    lines = [
        "[connection]",
        f"id={_kf_escape(PROFILE_PREFIX + ssid)}",
        f"uuid={conn_uuid}",
        "type=wifi",
        f"interface-name={interface}",
        "autoconnect=true",
        "autoconnect-priority=10",
        "",
        "[wifi]",
        "mode=infrastructure",
        f"ssid={ssid_bytes}",
    ]
    if hidden:
        lines.append("hidden=true")
    lines.append("")
    if security in ("wpa-psk", "sae"):
        lines += ["[wifi-security]", f"key-mgmt={security}", f"psk={_kf_escape(password or '')}", ""]
    elif security == "owe":
        lines += ["[wifi-security]", "key-mgmt=owe", ""]
    elif security == "wpa-eap":
        lines += [
            "[wifi-security]",
            "key-mgmt=wpa-eap",
            "",
            "[802-1x]",
            "eap=peap;",
            f"identity={_kf_escape(identity or '')}",
            f"password={_kf_escape(password or '')}",
            "phase2-auth=mschapv2",
            "",
        ]
    elif security != "open":
        raise WifiError("unsupported")
    lines += ["[ipv4]", "method=auto", "", "[ipv6]", "addr-gen-mode=default", "method=auto", ""]
    return "\n".join(lines)


class NmcliNetwork(NetworkBackend):
    def __init__(
        self,
        cfg,
        runner: Runner = run_cmd,
        conn_dir: str = "/etc/NetworkManager/system-connections",
        dnsmasq_dir: str = "/etc/NetworkManager/dnsmasq-shared.d",
        sys_net: str = "/sys/class/net",
    ):
        self.iface = cfg.interface
        self._address = cfg.hotspot_address
        self._run_cmd = runner
        self._conn_dir = Path(conn_dir)
        self._dnsmasq_dir = Path(dnsmasq_dir)
        self._sys_net = Path(sys_net)
        ap = cfg.ap_interface
        if ap == "auto":
            ap = "wlan1" if (self._sys_net / "wlan1").exists() and self.iface != "wlan1" else "uap0"
        if ap == self.iface:
            raise ValueError("wifi.ap_interface must differ from wifi.interface")
        self.ap_iface = ap
        self._virtual_ap = ap == "uap0"
        self.shares_radio = self._virtual_ap
        self._hotspot_ssid: Optional[str] = None
        self._ap = AccessPoint(self._run, self._address)
        self._scan_cache: List[WifiNetwork] = []

    async def _run(self, *args: str, timeout: float = 60.0, check: bool = True) -> Result:
        rc, out, err = await self._run_cmd(list(args), timeout)
        if check and rc != 0:
            raise RuntimeError(f"{' '.join(args[:4])}... failed ({rc}): {err.strip() or out.strip()}")
        return rc, out, err

    # ----- scanning / status -------------------------------------------------

    async def scan(self) -> List[WifiNetwork]:
        if self._ap.iface == self.iface:
            return list(self._scan_cache)  # the radio is the access point; it can't scan now
        return await self._scan_nm()

    async def _scan_nm(self) -> List[WifiNetwork]:
        _, out, _ = await self._run(
            "nmcli", "-t", "-f", SCAN_FIELDS, "device", "wifi", "list",
            "ifname", self.iface, "--rescan", "yes", timeout=30, check=False,
        )
        return parse_scan(out, exclude=[self._hotspot_ssid] if self._hotspot_ssid else [])

    async def current(self) -> Optional[WifiNetwork]:
        _, state, _ = await self._run(
            "nmcli", "-t", "-g", "GENERAL.STATE", "device", "show", self.iface, check=False
        )
        if not state.strip().startswith("100"):
            return None
        _, out, _ = await self._run(
            "nmcli", "-t", "-f", SCAN_FIELDS, "device", "wifi", "list",
            "ifname", self.iface, "--rescan", "no", check=False,
        )
        for net in parse_scan(out):
            if net.in_use:
                return net
        return None

    async def local_ips(self) -> List[str]:
        rc, out, _ = await self._run("ip", "-j", "addr", "show", check=False)
        if rc != 0:
            return []
        try:
            ifaces = json.loads(out)
        except ValueError:
            return []
        ips = []
        for iface in ifaces:
            if iface.get("ifname") in ("lo", self.ap_iface):
                continue
            for addr in iface.get("addr_info", []):
                if addr.get("scope") == "global" and addr.get("local") and addr["local"] != self._address:
                    ips.append(addr["local"])
        return ips

    # ----- client connections -----------------------------------------------

    def _profile_path(self, ssid: str) -> Path:
        digest = hashlib.sha1(ssid.encode("utf-8")).hexdigest()[:12]
        return self._conn_dir / f"{PROFILE_PREFIX}{digest}.nmconnection"

    async def connect(self, ssid, password, identity, security, hidden, timeout) -> None:
        if security == "wep":
            raise WifiError("unsupported")
        path = self._profile_path(ssid)
        backup = path.read_text() if path.exists() else None
        m = re.search(r"^uuid=(\S+)", backup or "", re.M)
        conn_uuid = m.group(1) if m else str(uuid.uuid4())
        content = build_keyfile(conn_uuid, ssid, password, identity, security, hidden, self.iface)
        self._write_private(path, content)
        await self._load(path)
        rc, out, err = await self._run(
            "nmcli", "--wait", str(int(timeout)), "connection", "up", "uuid", conn_uuid,
            "ifname", self.iface, timeout=timeout + 15, check=False,
        )
        if rc == 0:
            return
        code = classify_nm_error(rc, f"{err}\n{out}")
        if code == "timeout":
            # A wrong WPA3 (SAE) password shows up as "association took too long": nmcli
            # times out while NetworkManager waits for a new password (state 60, need-auth).
            _, state, _ = await self._run(
                "nmcli", "-t", "-g", "GENERAL.STATE", "device", "show", self.iface, check=False
            )
            if state.strip().startswith("60"):
                code = "auth_failed"
        log.warning("connect to %r failed (%s): %s", ssid, code, err.strip())
        if backup is not None:
            self._write_private(path, backup)  # restore the previous (working) profile
            await self._load(path)
        else:
            await self._run("nmcli", "connection", "delete", "uuid", conn_uuid, check=False)
            if path.exists():
                path.unlink()
        raise WifiError(code, detail=err.strip())

    def _write_private(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.replace(tmp, path)

    async def _load(self, path: Path) -> None:
        rc, _, _ = await self._run("nmcli", "connection", "load", str(path), check=False)
        if rc != 0:
            await self._run("nmcli", "connection", "reload", check=False)

    async def forget_managed(self) -> None:
        _, out, _ = await self._run("nmcli", "-t", "-f", "NAME,UUID", "connection", "show", check=False)
        for line in out.splitlines():
            parts = split_terse(line)
            if len(parts) >= 2 and parts[0].startswith(PROFILE_PREFIX) and parts[0] != HOTSPOT_NAME:
                await self._run("nmcli", "connection", "delete", "uuid", parts[1], check=False)
        for path in self._conn_dir.glob(f"{PROFILE_PREFIX}*.nmconnection"):
            path.unlink()

    # ----- hotspot -----------------------------------------------------------
    #
    # hostapd + dnsmasq (see hostap.py), not NetworkManager's hotspot, which iPhones can't
    # join on this chip. In setup mode on a single radio the hotspot runs on wlan0 itself:
    # there's no client connection to keep, and a virtual AP next to an idle client
    # interface is fragile on the Pi's Broadcom chip (its firmware crashes on trixie).
    # Passthrough mode needs both at once, so it uses the virtual uap0.

    async def cleanup(self) -> None:
        """Undo a hotspot left by a previous run, so the client interface works again."""
        await self._ap.stop()
        await self._run("nmcli", "connection", "delete", "id", HOTSPOT_NAME, check=False)
        self._set_dns_hijack(False)
        await self._set_managed(self.iface, True)

    async def start_hotspot(self, ssid, password, mode, channel) -> int:
        await self.stop_hotspot()
        on_client = mode == "setup" and self._virtual_ap
        try:
            if on_client:
                self._scan_cache = await self._scan_nm()  # scan first: the AP can't
                await self._remove_virtual_ap()
                await self._set_managed(self.iface, False)
                iface = self.iface
            else:
                await self._ensure_ap_iface(managed=False)
                iface = self.ap_iface
            await self._ap.start(iface, ssid, password, channel, mode)
        except Exception as e:
            log.warning("hostapd hotspot failed (%s); using NetworkManager's instead", e)
            await self._ap.stop()
            if on_client:
                await self._set_managed(self.iface, True)
            await self._start_nm_hotspot(ssid, password, mode, channel)
        self._hotspot_ssid = ssid
        return channel

    async def stop_hotspot(self) -> None:
        on_client = self._ap.iface == self.iface
        await self._ap.stop()
        await self._run("nmcli", "connection", "down", "id", HOTSPOT_NAME, check=False)
        await self._run("nmcli", "connection", "delete", "id", HOTSPOT_NAME, check=False)
        self._set_dns_hijack(False)
        if on_client:
            await self._set_managed(self.iface, True)

    async def _set_managed(self, iface: str, managed: bool) -> None:
        await self._run("nmcli", "device", "set", iface, "managed", "yes" if managed else "no", check=False)
        if not managed or iface != self.iface:
            return
        for _ in range(30):  # until NetworkManager can use it again (state >= 30 "disconnected")
            _, state, _ = await self._run(
                "nmcli", "-t", "-g", "GENERAL.STATE", "device", "show", iface, check=False
            )
            code = state.strip().split(" ", 1)[0]
            if code.isdigit() and int(code) >= 30:
                return
            await asyncio.sleep(0.5)

    async def _remove_virtual_ap(self) -> None:
        if self._virtual_ap and (self._sys_net / self.ap_iface).exists():
            await self._run("iw", "dev", self.ap_iface, "del", check=False)

    async def _ensure_ap_iface(self, managed: bool) -> None:
        if not (self._sys_net / self.ap_iface).exists():
            if not self._virtual_ap:
                raise RuntimeError(f"hotspot interface {self.ap_iface} not found")
            await self._run("iw", "dev", self.iface, "interface", "add", self.ap_iface, "type", "__ap")
            # Give the virtual interface its own (locally administered) MAC address.
            try:
                mac = (self._sys_net / self.iface / "address").read_text().strip().split(":")
                mac[0] = f"{int(mac[0], 16) | 0x02:02x}"
                await self._run("ip", "link", "set", self.ap_iface, "address", ":".join(mac), check=False)
            except (OSError, ValueError, IndexError):
                pass
        for _ in range(20):  # wait for NetworkManager to see the interface
            rc, _, _ = await self._run(
                "nmcli", "device", "set", self.ap_iface, "managed", "yes" if managed else "no", check=False
            )
            if rc == 0:
                return
            await asyncio.sleep(0.5)
        raise RuntimeError(f"NetworkManager did not pick up {self.ap_iface}")

    def _set_dns_hijack(self, enabled: bool) -> None:
        path = self._dnsmasq_dir / DNS_HIJACK_FILE
        if enabled:
            self._dnsmasq_dir.mkdir(parents=True, exist_ok=True)
            # Every name resolves to the device, so phones open the setup page.
            path.write_text(f"address=/#/{self._address}\n")
        elif path.exists():
            path.unlink()

    async def _start_nm_hotspot(self, ssid, password, mode, channel) -> None:
        """Fallback when hostapd is missing or fails. Android joins this; iPhones may not."""
        await self._ensure_ap_iface(managed=True)
        self._set_dns_hijack(mode == "setup")
        band = "a" if channel > 14 else "bg"
        args = [
            "nmcli", "connection", "add", "save", "no",
            "type", "wifi", "ifname", self.ap_iface, "con-name", HOTSPOT_NAME,
            "autoconnect", "no", "ssid", ssid,
            "802-11-wireless.mode", "ap",
            "802-11-wireless.band", band,
            "802-11-wireless.channel", str(channel),
            "ipv4.method", "shared",
            "ipv4.addresses", f"{self._address}/24",
            "ipv6.method", "disabled",
        ]
        if password:
            args += [
                "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password,
                "wifi-sec.proto", "rsn", "wifi-sec.pairwise", "ccmp", "wifi-sec.group", "ccmp",
                "wifi-sec.pmf", "disable",  # at least drops SAE (WPA3)
            ]
        await self._run(*args)
        await self._run("nmcli", "--wait", "20", "connection", "up", "id", HOTSPOT_NAME, timeout=30)
