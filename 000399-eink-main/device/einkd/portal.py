"""Local HTTP server: setup page for phones on the hotspot + captive-portal redirects.

The same JSON commands as Bluetooth are exposed at POST /api/rpc, so the
website's dev simulator (and the on-device page) use the identical protocol.
"""

from __future__ import annotations

import ipaddress
import json
import logging
from pathlib import Path
from typing import Optional

from aiohttp import web

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"


class PortalServer:
    def __init__(self, cfg, rpc, controller, net=None, display=None):
        self._cfg = cfg
        self._rpc = rpc
        self._controller = controller
        self._net = net
        self._display = display
        self._runner: Optional[web.AppRunner] = None
        self._hotspot_net = ipaddress.ip_network(f"{cfg.wifi.hotspot_address}/24", strict=False)
        self.app = self._build()

    def _build(self) -> web.Application:
        app = web.Application(middlewares=[self._cors, self._guard], client_max_size=64 * 1024)
        app.router.add_get("/", self._index)
        app.router.add_get("/api/status", self._status)
        app.router.add_get("/api/info", self._info)
        app.router.add_post("/api/rpc", self._rpc_call)
        app.router.add_post("/api/start-setup", self._start_setup)
        app.router.add_get("/dev/screen.png", self._screen)
        app.router.add_post("/dev/portal-login", self._portal_login)
        app.router.add_route("*", "/{tail:.*}", self._catch_all)
        return app

    async def start(self) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self._cfg.portal.host, self._cfg.portal.port)
        await site.start()
        log.info("setup portal listening on %s:%s", self._cfg.portal.host, self._cfg.portal.port)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    # ----- middleware ----------------------------------------------------------------

    def _allowed_client(self, request: web.Request) -> bool:
        if not self._cfg.portal.restrict_to_hotspot:
            return True
        try:
            addr = ipaddress.ip_address((request.remote or "").split("%")[0])
        except ValueError:
            return False
        if getattr(addr, "ipv4_mapped", None):
            addr = addr.ipv4_mapped
        return addr.is_loopback or addr in self._hotspot_net

    @web.middleware
    async def _guard(self, request: web.Request, handler):
        if request.path.startswith(("/api/", "/dev/")) and not self._allowed_client(request):
            # Once the device is on a LAN, nobody there may reconfigure it.
            return web.json_response({"error": "forbidden"}, status=403)
        return await handler(request)

    @web.middleware
    async def _cors(self, request: web.Request, handler):
        origin = request.headers.get("Origin")
        allowed = origin and origin in self._cfg.portal.cors_origins
        if request.method == "OPTIONS" and allowed:
            resp = web.Response(status=204)
        else:
            resp = await handler(request)
        if allowed:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Vary"] = "Origin"
        return resp

    # ----- handlers ------------------------------------------------------------------

    async def _index(self, request: web.Request) -> web.StreamResponse:
        if self._should_redirect(request):
            return self._redirect()
        return web.FileResponse(STATIC / "portal.html", headers={"Cache-Control": "no-store"})

    async def _status(self, request: web.Request) -> web.Response:
        return _json(self._controller.status())

    async def _info(self, request: web.Request) -> web.Response:
        return _json(self._controller.info())

    async def _rpc_call(self, request: web.Request) -> web.Response:
        try:
            msg = await request.json()
        except ValueError:
            return _json({"id": None, "ok": False, "error": {"code": "bad_message", "message": "Invalid JSON."}}, 400)
        if not isinstance(msg, dict):
            return _json({"id": None, "ok": False, "error": {"code": "bad_message", "message": "Expected an object."}}, 400)
        return _json(await self._rpc.dispatch(msg))

    async def _start_setup(self, request: web.Request) -> web.Response:
        """Re-run setup from the Pi itself: curl -X POST localhost/api/start-setup?minutes=10"""
        try:
            addr = ipaddress.ip_address((request.remote or "").split("%")[0])
        except ValueError:
            addr = None
        if addr is None or not addr.is_loopback:
            return web.json_response({"error": "forbidden"}, status=403)  # not even hotspot clients
        try:
            minutes = float(request.query.get("minutes", "10"))
        except ValueError:
            minutes = 10.0
        await self._controller.start_setup(minutes)
        return _json({"ok": True, "status": self._controller.status()})

    async def _screen(self, request: web.Request) -> web.StreamResponse:
        img = getattr(self._display, "last_image", None)
        if img is None:
            raise web.HTTPNotFound()
        import io

        buf = io.BytesIO()
        img.convert("L").save(buf, format="PNG")
        return web.Response(body=buf.getvalue(), content_type="image/png", headers={"Cache-Control": "no-store"})

    async def _portal_login(self, request: web.Request) -> web.Response:
        login = getattr(self._net, "portal_login", None)
        if login is None:
            raise web.HTTPNotFound()
        login()
        return _json({"ok": True})

    def _should_redirect(self, request: web.Request) -> bool:
        if not self._cfg.portal.restrict_to_hotspot:
            return False
        host = (request.host or "").split(":")[0]
        return host not in (self._cfg.wifi.hotspot_address, "localhost", "127.0.0.1")

    def _redirect(self) -> web.Response:
        # Any foreign URL (captive.apple.com, connectivitycheck.gstatic.com, ...)
        # gets bounced to the setup page, which makes phones pop it open.
        return web.Response(status=302, headers={"Location": f"http://{self._cfg.wifi.hotspot_address}/"})

    async def _catch_all(self, request: web.Request) -> web.StreamResponse:
        if self._cfg.portal.restrict_to_hotspot and request.method in ("GET", "HEAD"):
            return self._redirect()
        raise web.HTTPNotFound()


def _json(data, status: int = 200) -> web.Response:
    return web.Response(
        text=json.dumps(data), status=status, content_type="application/json", headers={"Cache-Control": "no-store"}
    )
