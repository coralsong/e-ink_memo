"""The frame's own hotspot: hostapd + dnsmasq (+ NAT in passthrough mode).

NetworkManager's hotspot isn't used. On Broadcom (brcmfmac) chips like the Pi 3B+'s it
always advertises WPA-PSK-SHA256 (and SAE unless PMF is off), which iPhones prefer and
the chip's access point can't do, so iPhones fail with "Unable to join the network".
hostapd lets us advertise plain WPA2-PSK (CCMP) only, which every phone can join.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Awaitable, Callable, List, Optional, Sequence, Tuple

log = logging.getLogger(__name__)

Result = Tuple[int, str, str]
Runner = Callable[..., Awaitable[Result]]
Spawner = Callable[..., Awaitable[asyncio.subprocess.Process]]

NAT_TABLE = "einkd"


def hostapd_conf(iface: str, ssid: str, password: Optional[str], channel: int, country: Optional[str]) -> str:
    if password is not None and (len(password) < 8 or len(password) > 63 or "\n" in password):
        raise ValueError("hotspot password must be 8-63 characters")
    lines = [
        f"interface={iface}",
        "driver=nl80211",
        f"ssid={ssid}",
        "utf8_ssid=1",
        f"hw_mode={'a' if channel > 14 else 'g'}",
        f"channel={channel}",
        "ieee80211n=1",
        "wmm_enabled=1",
        "auth_algs=1",
        "ignore_broadcast_ssid=0",
        # Log associations at info level: the journal then shows whether phones get in.
        "logger_stdout=-1",
        "logger_stdout_level=2",
    ]
    if country:
        lines += [f"country_code={country}", "ieee80211d=1"]
    if password is not None:
        lines += [
            "wpa=2",
            "wpa_key_mgmt=WPA-PSK",  # plain WPA2 only: no SHA256 AKM, no SAE
            "wpa_pairwise=CCMP",
            "rsn_pairwise=CCMP",
            "ieee80211w=0",
            f"wpa_passphrase={password}",
        ]
    return "\n".join(lines) + "\n"


def dnsmasq_args(iface: str, address: str, mode: str, pid_file: str = "/run/einkd/dnsmasq.pid") -> List[str]:
    prefix = address.rsplit(".", 1)[0]
    args = [
        "dnsmasq",
        "--keep-in-foreground",
        "--conf-file=/dev/null",
        "--bind-interfaces",
        f"--interface={iface}",
        "--except-interface=lo",
        f"--listen-address={address}",
        f"--dhcp-range={prefix}.10,{prefix}.250,255.255.255.0,1h",
        f"--dhcp-option=option:router,{address}",
        f"--dhcp-option=option:dns-server,{address}",
        "--dhcp-authoritative",
        "--leasefile-ro",
        f"--pid-file={pid_file}",
        "--log-facility=-",
        "--log-dhcp",
    ]
    if mode == "setup":
        # Every name resolves to the frame, so phones open its setup page by themselves.
        # Option 114 (RFC 8910) also tells iOS/Android where the "captive portal" is.
        args += ["--no-resolv", f"--address=/#/{address}", f"--dhcp-option=114,http://{address}/"]
    return args


def parse_country(iw_reg: str) -> Optional[str]:
    m = re.search(r"^country ([A-Z]{2}):", iw_reg, re.M)
    return m.group(1) if m and m.group(1) != "00" else None


class AccessPoint:
    """hostapd + dnsmasq on one interface; NAT to the uplink in passthrough mode."""

    def __init__(self, run: Runner, address: str, run_dir: str = "/run/einkd", spawn: Optional[Spawner] = None):
        self._run = run
        self._address = address
        self._run_dir = Path(run_dir)
        self._spawn = spawn or asyncio.create_subprocess_exec
        self._procs: List[asyncio.subprocess.Process] = []
        self._tasks: List[asyncio.Task] = []
        self.iface: Optional[str] = None

    @property
    def active(self) -> bool:
        return self.iface is not None

    async def start(self, iface: str, ssid: str, password: Optional[str], channel: int, mode: str) -> None:
        await self.stop()
        self._run_dir.mkdir(parents=True, exist_ok=True)
        _, reg, _ = await self._run("iw", "reg", "get", check=False)
        conf = self._run_dir / "hostapd.conf"
        conf.write_text(hostapd_conf(iface, ssid, password, channel, parse_country(reg)))
        conf.chmod(0o600)

        await self._run("ip", "addr", "flush", "dev", iface, check=False)
        await self._run("ip", "link", "set", iface, "up")
        await self._run("ip", "addr", "add", f"{self._address}/24", "dev", iface)
        self.iface = iface
        try:
            await self._start_hostapd(conf)
            await self._start_proc("dnsmasq", dnsmasq_args(iface, self._address, mode, str(self._run_dir / "dnsmasq.pid")))
            if mode == "passthrough":
                await self._enable_nat(iface)
        except Exception:
            await self.stop()
            raise
        log.info("hotspot %r up on %s (channel %d, %s)", ssid, iface, channel, mode)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for proc in self._procs:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
        self._procs, self._tasks = [], []
        await self._run("nft", "delete", "table", "ip", NAT_TABLE, check=False)
        if self.iface:
            await self._run("ip", "addr", "flush", "dev", self.iface, check=False)
        self.iface = None

    async def _start_hostapd(self, conf: Path) -> None:
        proc = await self._spawn(
            "hostapd", str(conf),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        self._procs.append(proc)
        recent: List[str] = []

        async def wait_enabled() -> bool:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    return False  # exited
                line = raw.decode(errors="replace").rstrip()
                recent.append(line)
                log.debug("hostapd: %s", line)
                if "AP-ENABLED" in line:
                    return True

        try:
            ready = await asyncio.wait_for(wait_enabled(), 20)
        except asyncio.TimeoutError:
            ready = False
        if not ready:
            raise RuntimeError("hostapd didn't start: " + " | ".join(recent[-4:]))
        self._tasks.append(asyncio.ensure_future(self._drain("hostapd", proc)))

    async def _start_proc(self, name: str, args: Sequence[str]) -> None:
        proc = await self._spawn(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        self._procs.append(proc)
        await asyncio.sleep(0.5)
        if proc.returncode is not None:
            out = (await proc.stdout.read()).decode(errors="replace").strip()
            raise RuntimeError(f"{name} exited: {out[-300:]}")
        self._tasks.append(asyncio.ensure_future(self._drain(name, proc)))

    async def _drain(self, name: str, proc: asyncio.subprocess.Process) -> None:
        """Log what hostapd/dnsmasq say: phones joining, leaving, getting addresses."""
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode(errors="replace").rstrip()
            interesting = any(k in line for k in ("AP-STA", "DHCPACK", "deauthenticated", "disassociated", "WPA:", "failed"))
            log.log(logging.INFO if interesting else logging.DEBUG, "%s: %s", name, line)
        if self.iface:
            log.warning("%s exited (code %s)", name, proc.returncode)

    async def _enable_nat(self, iface: str) -> None:
        prefix = self._address.rsplit(".", 1)[0]
        rules = self._run_dir / "nat.nft"
        rules.write_text(
            f"table ip {NAT_TABLE}\ndelete table ip {NAT_TABLE}\n"
            f"table ip {NAT_TABLE} {{\n"
            f"  chain post {{ type nat hook postrouting priority srcnat; policy accept;\n"
            f'    ip saddr {prefix}.0/24 oifname != "{iface}" masquerade\n  }}\n}}\n'
        )
        await self._run("nft", "-f", str(rules))
        await self._run("sysctl", "-qw", "net.ipv4.ip_forward=1")

