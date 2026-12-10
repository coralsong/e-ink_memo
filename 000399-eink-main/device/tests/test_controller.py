import asyncio
import tempfile
import unittest

from einkd.cloud import CloudError
from einkd.config import Config
from einkd.connectivity import Connectivity
from einkd.controller import Controller, RpcError
from einkd.display import DisplayManager, NullDriver, PanelGuard, render
from einkd.identity import Identity
from einkd.network.fake import FakeNetwork
from einkd.rpc import RpcHandler
from einkd.screens import build_screen


class FakeCloud:
    def __init__(self):
        self.calls = []
        self.claimed = False
        self.fail = False

    async def checkin(self, body):
        self.calls.append(body)
        if self.fail:
            raise CloudError("down")
        if body.get("local_setup"):
            self.claimed = True  # set up from right next to the frame: added automatically
        resp = {"claimed": self.claimed, "name": "Kitchen" if self.claimed else None}
        if body.get("pairing_token") == "good":
            self.claimed = True
            resp = {"claimed": True, "name": "Kitchen"}
        elif body.get("pairing_token"):
            resp["pairing_error"] = "expired"
        return resp


class FakeBle:
    def __init__(self):
        self.active = False

    async def start(self):
        self.active = True

    async def stop(self):
        self.active = False


def make_cfg(**wifi):
    cfg = Config()
    cfg.wifi.backend = "fake"
    cfg.wifi.boot_grace_s = 0.05
    cfg.wifi.connectivity_wait_s = 0.2
    cfg.wifi.offline_grace_s = 0
    cfg.wifi.setup_linger_s = 0
    cfg.wifi.fake_portal_login_s = 3600
    for k, v in wifi.items():
        setattr(cfg.wifi, k, v)
    return cfg


class ControllerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg()
        self.cfg.device.state_dir = self.tmp.name
        self.make()

    def make(self, **wifi):
        for k, v in wifi.items():
            setattr(self.cfg.wifi, k, v)
        self.identity = Identity(self.tmp.name, "Eink")
        self.net = FakeNetwork(self.cfg.wifi, connect_delay=0.01)
        self.cloud = FakeCloud()
        self.ble = FakeBle()
        self.c = Controller(self.cfg, self.net, Connectivity(self.cfg.connectivity, self.net), self.cloud, self.identity)
        self.c.set_ble(self.ble)
        self.statuses = []
        self.c.add_listener(self.statuses.append)
        self.rpc = RpcHandler(self.c)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def wait_state(self, state, timeout=3.0):
        for _ in range(int(timeout / 0.01)):
            if self.c.state == state:
                return
            await asyncio.sleep(0.01)
        self.fail(f"state is {self.c.state}, wanted {state}")

    async def test_boot_without_wifi_enters_setup_with_hotspot_and_ble(self):
        await self.c._boot()
        self.assertEqual(self.c.state, "setup")
        self.assertTrue(self.ble.active)
        self.assertEqual(self.net.hotspot["mode"], "setup")
        self.assertEqual(self.net.hotspot["ssid"], self.identity.hotspot_ssid)

    async def test_boot_with_known_wifi_goes_online_and_checks_in(self):
        self.make(fake_start_connected="Home WiFi")
        await self.c._boot()
        self.assertEqual(self.c.state, "online")
        self.assertFalse(self.ble.active)
        self.assertIsNone(self.net.hotspot)
        self.assertEqual(len(self.cloud.calls), 1)
        self.assertNotIn("local_setup", self.cloud.calls[0])
        st = self.c.status()
        self.assertFalse(st["cloud"]["claimed"])
        self.assertIsNone(build_screen(st))  # panel stays with eink-frame.py

    async def test_scan_and_connect_with_pairing_token(self):
        await self.c._boot()
        res = await self.rpc.dispatch({"id": 1, "cmd": "scan"})
        self.assertTrue(res["ok"])
        self.assertIn("Home WiFi", [n["ssid"] for n in res["result"]["networks"]])
        res = await self.rpc.dispatch(
            {"id": 2, "cmd": "connect", "ssid": "Home WiFi", "password": "password123", "pairing_token": "good"}
        )
        self.assertEqual(res, {"id": 2, "ok": True, "result": {"attempt": 1}})
        await self.wait_state("online")
        st = self.c.status()
        self.assertEqual(st["attempt"]["result"], "connected")
        self.assertTrue(st["cloud"]["claimed"])
        self.assertEqual(st["cloud"]["name"], "Kitchen")
        self.assertTrue(self.cloud.calls[-1]["local_setup"])
        self.assertEqual(self.cloud.calls[-1]["pairing_token"], "good")
        self.assertEqual(self.net.connect_calls[0]["security"], "wpa-psk")  # inferred from scan
        self.assertTrue(self.identity.claimed)

    async def test_wrong_password_returns_to_setup_with_error(self):
        await self.c._boot()
        await self.c.scan()
        await self.c.connect("Home WiFi", password="wrongpass1")
        await asyncio.sleep(0.05)
        await self.wait_state("setup")
        st = self.c.status()
        self.assertEqual(st["attempt"]["result"], "failed")
        self.assertEqual(st["attempt"]["error"]["code"], "auth_failed")
        self.assertEqual(self.net.hotspot["mode"], "setup")
        screen = build_screen(st)
        self.assertEqual(screen.title, "Connect to Wi-Fi")
        self.assertEqual(screen.lines, [])
        self.assertTrue(screen.qr.startswith(f"WIFI:T:WPA;S:{self.identity.hotspot_ssid};P:"))

    async def test_captive_portal_flow(self):
        await self.c._boot()
        await self.c.scan()
        await self.c.connect("Coffee Shop Guest")
        await self.wait_state("portal")
        st = self.c.status()
        self.assertEqual(st["portal"], {"detected": True, "ssid": "Coffee Shop Guest"})
        self.assertEqual(self.net.hotspot["mode"], "passthrough")
        self.assertEqual(self.net.hotspot["channel"], 1)  # follows the client's channel
        self.assertTrue(self.ble.active)
        await self.c.tick()
        self.assertEqual(self.c.state, "portal")
        self.net.portal_login()
        await self.c.tick()
        self.assertEqual(self.c.state, "online")
        await self.c.tick()  # linger (0s) elapsed -> tear down
        self.assertFalse(self.ble.active)
        self.assertIsNone(self.net.hotspot)

    async def test_no_internet_network_offers_portal_undetected(self):
        await self.c._boot()
        await self.c.connect("Lab (no internet)", password="labpass123", security="wpa-psk")
        await self.wait_state("portal")
        self.assertFalse(self.c.status()["portal"]["detected"])

    async def test_enterprise_and_hidden(self):
        await self.c._boot()
        await self.c.scan()
        with self.assertRaises(RpcError):
            await self.c.connect("Office", password="hunter2")  # missing username
        await self.c.connect("Office", password="hunter2", identity="alice")
        await self.wait_state("online")
        self.assertEqual(self.net.connect_calls[-1]["security"], "wpa-eap")
        self.make()
        await self.c._boot()
        await self.c.connect("Secret Lab", password="hiddenpass", hidden=True)
        await self.wait_state("online")

    async def test_validation_errors(self):
        await self.c._boot()
        cases = [
            {"cmd": "connect", "ssid": ""},
            {"cmd": "connect", "ssid": "x" * 33},
            {"cmd": "connect", "ssid": "Home WiFi", "password": "short", "security": "wpa-psk"},
            {"cmd": "connect", "ssid": "Old", "password": "whatever1", "security": "wep"},
            {"cmd": "nope"},
        ]
        for msg in cases:
            res = await self.rpc.dispatch(msg)
            self.assertFalse(res["ok"], msg)

    async def test_busy_while_connecting(self):
        await self.c._boot()
        self.net._delay = 0.2
        await self.c.connect("Home WiFi", password="password123", security="wpa-psk")
        with self.assertRaises(RpcError) as cm:
            await self.c.connect("Home WiFi", password="password123", security="wpa-psk")
        self.assertEqual(cm.exception.code, "busy")
        await self.wait_state("online")

    async def test_losing_wifi_reenters_setup(self):
        self.make(fake_start_connected="Home WiFi")
        await self.c._boot()
        self.net.drop()
        await self.c.tick()  # starts offline timer
        await self.c.tick()  # grace (0s) elapsed
        self.assertEqual(self.c.state, "setup")
        self.assertTrue(self.ble.active)

    async def test_start_setup_stays_up_while_online_until_it_times_out(self):
        self.make(fake_start_connected="Home WiFi")
        clock = [1000.0]
        self.c._clock = lambda: clock[0]
        await self.c._boot()
        self.assertEqual(self.c.state, "online")
        await self.c.start_setup(minutes=10)
        self.assertEqual(self.c.state, "setup")
        self.assertEqual(self.net.hotspot["mode"], "setup")
        await self.c.tick()  # internet still works, but setup was started by hand
        self.assertEqual(self.c.state, "setup")
        clock[0] += 11 * 60
        await self.c.tick()
        self.assertEqual(self.c.state, "online")

    async def test_connect_waits_for_a_hotspot_restart_in_progress(self):
        await self.c._boot()
        async with self.c._transition:  # e.g. the hotspot restarting after a failed attempt
            task = asyncio.ensure_future(
                self.rpc.dispatch({"id": 1, "cmd": "connect", "ssid": "Home WiFi", "password": "password123"})
            )
            await asyncio.sleep(0.05)
            self.assertFalse(task.done())
            self.assertEqual(self.c.state, "setup")
        res = await task
        self.assertTrue(res["ok"])
        await self.wait_state("online")

    async def test_setup_hotspot_uses_configured_channel_even_when_connected(self):
        self.make(fake_start_connected="Home WiFi")
        await self.c._boot()
        self.c._wifi["channel"] = 36
        await self.c.start_setup(minutes=5)
        self.assertEqual(self.net.hotspot["channel"], self.cfg.wifi.hotspot_channel)

    async def test_phone_setup_without_token_is_added_automatically(self):
        await self.c._boot()
        await self.c.connect("Home WiFi", password="password123", security="wpa-psk")
        await self.wait_state("online")
        self.assertTrue(self.cloud.calls[-1]["local_setup"])
        self.assertNotIn("pairing_token", self.cloud.calls[-1])
        self.assertTrue(self.c.status()["cloud"]["claimed"])
        await self.c._checkin(force=True)
        self.assertNotIn("local_setup", self.cloud.calls[-1])  # only until added

    async def test_portal_screen_is_just_qr_and_words(self):
        await self.c._boot()
        await self.c.connect("Coffee Shop Guest")
        await self.wait_state("portal")
        screen = build_screen(self.c.status())
        self.assertEqual((screen.title, screen.lines), ("Sign in to Wi-Fi", []))
        self.assertTrue(screen.qr.startswith("WIFI:"))

    async def test_cloud_down_still_online(self):
        self.make(fake_start_connected="Home WiFi")
        self.cloud.fail = True
        await self.c._boot()
        self.assertEqual(self.c.state, "online")
        self.assertEqual(self.c.status()["cloud"]["error"], "down")

    async def test_every_screen_renders(self):
        sizes = [(250, 122), (400, 300), (800, 480)]
        await self.c._boot()
        await self.c.connect("Coffee Shop Guest")
        await self.wait_state("portal")
        seen = set()
        for st in self.statuses:
            screen = build_screen(st)
            if screen and screen.key() not in seen:
                seen.add(screen.key())
                for size in sizes:
                    img = render(screen, size)
                    self.assertEqual(img.size, size)
        self.assertGreaterEqual(len(seen), 2)


    async def test_display_holds_panel_during_setup_and_releases_when_online(self):
        hold = f"{self.tmp.name}/run/hold"
        guard = PanelGuard(hold, f"{self.tmp.name}/run/panel.lock")
        shown = []

        class Driver(NullDriver):
            def show(self, img):
                shown.append(img.size)

        display = DisplayManager(Driver(), show_idle=False, guard=guard)
        self.c.add_listener(display.on_status)
        await self.c._boot()  # -> setup screen
        await display._task
        self.assertTrue(shown)
        import os

        self.assertTrue(os.path.exists(hold))
        await self.c.connect("Home WiFi", password="password123", security="wpa-psk", pairing_token="good")
        await self.wait_state("online")
        await asyncio.sleep(0.05)
        if display._task:
            await display._task
        self.assertTrue(self.c.status()["cloud"]["claimed"])
        self.assertFalse(os.path.exists(hold))  # eink-frame.py may draw again
        await display.close()


if __name__ == "__main__":
    unittest.main()
