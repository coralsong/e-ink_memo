import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from einkd.network.hostap import dnsmasq_args, hostapd_conf, parse_country
from einkd.network.nmcli import NmcliNetwork


class HostapdConfTest(unittest.TestCase):
    def test_plain_wpa2_only(self):
        """iPhones pick WPA-PSK-SHA256/SAE when offered, and the Pi's Broadcom AP can't do either."""
        conf = hostapd_conf("wlan0", "Frame-TEST", "secretpass", 6, "US")
        lines = conf.splitlines()
        self.assertIn("wpa=2", lines)
        self.assertIn("wpa_key_mgmt=WPA-PSK", lines)
        self.assertIn("rsn_pairwise=CCMP", lines)
        self.assertIn("ieee80211w=0", lines)
        self.assertIn("hw_mode=g", lines)
        self.assertIn("country_code=US", lines)
        self.assertNotIn("SHA256", conf)
        self.assertNotIn("SAE", conf)

    def test_5ghz_open_and_bad_password(self):
        conf = hostapd_conf("uap0", "Frame-TEST", None, 36, None)
        self.assertIn("hw_mode=a", conf)
        self.assertNotIn("wpa=", conf)
        self.assertNotIn("country_code", conf)
        with self.assertRaises(ValueError):
            hostapd_conf("wlan0", "x", "short", 6, None)

    def test_dnsmasq_setup_mode_redirects_everything(self):
        setup = dnsmasq_args("wlan0", "10.42.0.1", "setup")
        self.assertIn("--address=/#/10.42.0.1", setup)
        self.assertIn("--dhcp-option=114,http://10.42.0.1/", setup)
        passthrough = dnsmasq_args("uap0", "10.42.0.1", "passthrough")
        self.assertFalse(any(a.startswith("--address=") for a in passthrough))

    def test_parse_country(self):
        self.assertEqual(parse_country("global\ncountry US: DFS-FCC\n"), "US")
        self.assertIsNone(parse_country("global\ncountry 00: DFS-UNSET\n"))


class FakeAP:
    def __init__(self, fail=False):
        self.iface = None
        self.fail = fail
        self.started = []

    async def start(self, iface, ssid, password, channel, mode):
        if self.fail:
            raise RuntimeError("hostapd missing")
        self.iface = iface
        self.started.append((iface, mode, channel))

    async def stop(self):
        self.iface = None


class NmcliHotspotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "net" / "wlan0").mkdir(parents=True)
        (root / "net" / "uap0").mkdir()
        self.calls = []

        async def runner(args, timeout):
            self.calls.append(list(args))
            if args[:3] == ["nmcli", "-t", "-g"]:
                return 0, "30 (disconnected)\n", ""
            if "wifi" in args and "list" in args:
                return 0, " :Home:6:2437 MHz:70:WPA2\n", ""
            return 0, "", ""

        cfg = SimpleNamespace(interface="wlan0", hotspot_address="10.42.0.1", ap_interface="auto")
        self.net = NmcliNetwork(cfg, runner=runner, dnsmasq_dir=str(root / "dns"), sys_net=str(root / "net"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_(self, coro):
        return asyncio.run(coro)

    def test_setup_runs_on_wlan0_and_serves_cached_scan(self):
        self.net._ap = ap = FakeAP()
        self.run_(self.net.start_hotspot("Frame-TEST", "secretpass", "setup", 6))
        self.assertEqual(ap.started, [("wlan0", "setup", 6)])
        self.assertIn(["nmcli", "device", "set", "wlan0", "managed", "no"], self.calls)
        self.assertIn(["iw", "dev", "uap0", "del"], self.calls)
        self.calls.clear()
        nets = self.run_(self.net.scan())
        self.assertEqual([n.ssid for n in nets], ["Home"])
        self.assertEqual(self.calls, [], "no rescan while the radio is the access point")
        self.run_(self.net.stop_hotspot())
        self.assertIn(["nmcli", "device", "set", "wlan0", "managed", "yes"], self.calls)

    def test_passthrough_uses_the_virtual_interface(self):
        self.net._ap = ap = FakeAP()
        self.run_(self.net.start_hotspot("Frame-TEST", "secretpass", "passthrough", 36))
        self.assertEqual(ap.started, [("uap0", "passthrough", 36)])
        self.assertNotIn(["nmcli", "device", "set", "wlan0", "managed", "no"], self.calls)
        self.assertIn(["nmcli", "device", "set", "uap0", "managed", "no"], self.calls)

    def test_falls_back_to_networkmanager_without_hostapd(self):
        self.net._ap = FakeAP(fail=True)
        self.run_(self.net.start_hotspot("Frame-TEST", "secretpass", "setup", 6))
        add = next(c for c in self.calls if c[:3] == ["nmcli", "connection", "add"])
        opts = {add[i]: add[i + 1] for i in range(len(add) - 1)}
        self.assertEqual(opts["ifname"], "uap0")
        self.assertEqual(opts["wifi-sec.pmf"], "disable")
        self.assertIn(["nmcli", "device", "set", "wlan0", "managed", "yes"], self.calls)


class FakeProc:
    def __init__(self, lines, exits=False):
        self.stdout = asyncio.StreamReader()
        for line in lines:
            self.stdout.feed_data(line.encode() + b"\n")
        if exits:
            self.stdout.feed_eof()
        self.returncode = 1 if exits else None
        self._done = asyncio.Event()

    def terminate(self):
        self.returncode = 0
        self.stdout.feed_eof()
        self._done.set()

    kill = terminate

    async def wait(self):
        await self._done.wait()
        return self.returncode


class AccessPointTest(unittest.TestCase):
    def _ap(self, hostapd_lines, hostapd_exits=False):
        from einkd.network.hostap import AccessPoint

        self.calls, self.spawned = [], []

        async def run(*args, timeout=60.0, check=True):
            self.calls.append(list(args))
            return 0, "country US: DFS-FCC\n" if args[:2] == ("iw", "reg") else "", ""

        async def spawn(*args, **kw):
            self.spawned.append(args[0])
            if args[0] == "hostapd":
                return FakeProc(hostapd_lines, hostapd_exits)
            return FakeProc([])

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return AccessPoint(run, "10.42.0.1", run_dir=self.tmp.name, spawn=spawn)

    def test_start_waits_for_ap_enabled_then_stops_cleanly(self):
        async def go():
            ap = self._ap(["Configuration file: x", "wlan0: AP-ENABLED"])
            await ap.start("wlan0", "Frame-TEST", "secretpass", 6, "passthrough")
            self.assertEqual(ap.iface, "wlan0")
            self.assertEqual(self.spawned, ["hostapd", "dnsmasq"])
            self.assertIn(["ip", "addr", "add", "10.42.0.1/24", "dev", "wlan0"], self.calls)
            self.assertTrue(any(c[:2] == ["nft", "-f"] for c in self.calls), "NAT in passthrough mode")
            conf = (Path(self.tmp.name) / "hostapd.conf").read_text()
            self.assertIn("country_code=US", conf)
            await ap.stop()
            self.assertIsNone(ap.iface)

        asyncio.run(go())

    def test_hostapd_failure_is_reported_and_cleaned_up(self):
        async def go():
            ap = self._ap(["nl80211: Could not configure driver mode"], hostapd_exits=True)
            with self.assertRaisesRegex(RuntimeError, "Could not configure driver mode"):
                await ap.start("wlan0", "Frame-TEST", "secretpass", 6, "setup")
            self.assertIsNone(ap.iface)
            self.assertEqual(self.spawned, ["hostapd"])

        asyncio.run(go())


class WrongWpa3PasswordTest(unittest.TestCase):
    def test_timeout_while_networkmanager_wants_a_new_password_is_auth_failed(self):
        from einkd.network.base import WifiError

        calls = []

        async def runner(args, timeout):
            calls.append(list(args))
            if "up" in args:
                return 3, "", "Error: Timeout expired (45 seconds)"
            if args[:3] == ["nmcli", "-t", "-g"]:
                return 0, "60 (need-auth)\n", ""
            return 0, "", ""

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "net" / "wlan0").mkdir(parents=True)
            cfg = SimpleNamespace(interface="wlan0", hotspot_address="10.42.0.1", ap_interface="uap0")
            net = NmcliNetwork(cfg, runner=runner, conn_dir=tmp, dnsmasq_dir=tmp, sys_net=str(Path(tmp) / "net"))
            with self.assertRaises(WifiError) as ctx:
                asyncio.run(net.connect("Home", "wrongpass1", None, "wpa-psk", False, 45))
        self.assertEqual(ctx.exception.code, "auth_failed")
