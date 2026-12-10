"""Transport-independent command handler (used by Bluetooth and the local portal)."""

from __future__ import annotations

import logging

from .controller import Controller, RpcError

log = logging.getLogger(__name__)


class RpcHandler:
    def __init__(self, controller: Controller):
        self._c = controller

    async def dispatch(self, msg: dict) -> dict:
        mid = msg.get("id")
        try:
            result = await self._call(msg)
            return {"id": mid, "ok": True, "result": result}
        except RpcError as e:
            return {"id": mid, "ok": False, "error": {"code": e.code, "message": e.message}}
        except Exception:
            log.exception("rpc %r failed", msg.get("cmd"))
            return {"id": mid, "ok": False, "error": {"code": "internal", "message": "Internal device error."}}

    async def _call(self, msg: dict):
        cmd = msg.get("cmd")
        if cmd in ("info", "hello"):
            return self._c.info()
        if cmd == "status":
            return self._c.status()
        if cmd == "scan":
            networks = await self._c.scan(refresh=bool(msg.get("refresh")))
            return {"networks": [n.to_dict() for n in networks]}
        if cmd == "connect":
            return await self._c.connect(
                ssid=msg.get("ssid"),
                password=msg.get("password"),
                identity=msg.get("identity"),
                security=msg.get("security"),
                hidden=msg.get("hidden", False),
                pairing_token=msg.get("pairing_token"),
            )
        raise RpcError("unknown_command", f"Unknown command {cmd!r}.")
