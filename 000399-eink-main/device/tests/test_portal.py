import tempfile
import unittest

from aiohttp.test_utils import TestClient, TestServer

from einkd.config import Config
from einkd.connectivity import Connectivity
from einkd.controller import Controller
from einkd.identity import Identity
from einkd.network.fake import FakeNetwork
from einkd.portal import PortalServer
from einkd.rpc import RpcHandler

from .test_controller import FakeCloud


class PortalTest(unittest.IsolatedAsyncioTestCase):
    async def make_client(self, restrict: bool):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = Config()
        cfg.device.state_dir = self.tmp.name
        cfg.portal.restrict_to_hotspot = restrict
        cfg.portal.cors_origins = ["http://localhost:8000"]
        net = FakeNetwork(cfg.wifi, connect_delay=0)
        identity = Identity(self.tmp.name, "Eink")
        controller = Controller(cfg, net, Connectivity(cfg.connectivity, net), FakeCloud(), identity)
        portal = PortalServer(cfg, RpcHandler(controller), controller, net=net)
        client = TestClient(TestServer(portal.app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        self.addCleanup(self.tmp.cleanup)
        return client

    async def test_rpc_and_status(self):
        client = await self.make_client(restrict=False)
        resp = await client.post("/api/rpc", json={"id": 5, "cmd": "scan"})
        body = await resp.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["id"], 5)
        resp = await client.get("/api/status")
        self.assertEqual((await resp.json())["state"], "starting")
        resp = await client.post("/api/rpc", data="nope")
        self.assertEqual(resp.status, 400)

    async def test_cors_for_simulator_origin(self):
        client = await self.make_client(restrict=False)
        resp = await client.options("/api/rpc", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(resp.status, 204)
        self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "http://localhost:8000")
        resp = await client.get("/api/status", headers={"Origin": "http://evil.example"})
        self.assertNotIn("Access-Control-Allow-Origin", resp.headers)

    async def test_captive_redirects_foreign_hosts(self):
        client = await self.make_client(restrict=True)
        resp = await client.get("/hotspot-detect.html", headers={"Host": "captive.apple.com"}, allow_redirects=False)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"], "http://10.42.0.1/")
        resp = await client.get("/", headers={"Host": "connectivitycheck.gstatic.com"}, allow_redirects=False)
        self.assertEqual(resp.status, 302)
        resp = await client.get("/", headers={"Host": "10.42.0.1"})
        self.assertEqual(resp.status, 200)
        self.assertIn("Set up Wi", await resp.text())
        # Loopback (test client) is allowed to use the API.
        resp = await client.get("/api/status", headers={"Host": "10.42.0.1"})
        self.assertEqual(resp.status, 200)

    async def test_start_setup_only_from_the_pi_itself(self):
        client = await self.make_client(restrict=True)
        resp = await client.post("/api/start-setup?minutes=5")  # test client connects over loopback
        self.assertEqual(resp.status, 200)
        self.assertEqual((await resp.json())["status"]["state"], "setup")
        resp = await client.post("/api/start-setup", headers={"X-Forwarded-For": "10.42.0.20"})
        self.assertEqual(resp.status, 200)  # headers don't matter, only the socket address

    async def test_start_setup_refuses_hotspot_clients(self):
        from unittest import mock

        client = await self.make_client(restrict=False)
        with mock.patch("aiohttp.web_request.BaseRequest.remote", new_callable=mock.PropertyMock, return_value="10.42.0.20"):
            resp = await client.post("/api/start-setup")
        self.assertEqual(resp.status, 403)


if __name__ == "__main__":
    unittest.main()
