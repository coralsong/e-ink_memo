"""Internet / captive-portal detection.

Fetches a URL that normally returns an empty 204 (same trick phones use).
  204 as expected       -> "full"
  any other response    -> "portal" (something intercepted the request)
  network error         -> "none"
"""

from __future__ import annotations

import asyncio
import http.client
import logging
from urllib.parse import urlparse

log = logging.getLogger(__name__)


class Connectivity:
    def __init__(self, cfg, backend):
        self._cfg = cfg
        self._backend = backend

    async def check(self) -> str:
        native = await self._backend.connectivity()
        if native is not None:
            return native
        return await asyncio.to_thread(self._http_check)

    def _http_check(self) -> str:
        u = urlparse(self._cfg.url)
        cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        conn = cls(u.hostname, u.port, timeout=self._cfg.timeout_s)
        try:
            conn.request("GET", u.path or "/", headers={"Cache-Control": "no-cache", "User-Agent": "einkd"})
            resp = conn.getresponse()
            body = resp.read(512)
        except OSError:
            return "none"
        except http.client.HTTPException:
            return "portal"
        finally:
            conn.close()
        if resp.status == self._cfg.expect_status and (resp.status != 204 or not body):
            return "full"
        log.info("connectivity check intercepted: HTTP %s", resp.status)
        return "portal"
