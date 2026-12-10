"""Client for the website's device API."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import aiohttp

log = logging.getLogger(__name__)


class CloudError(Exception):
    def __init__(self, message: str, status: Optional[int] = None, code: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.code = code


class CloudClient:
    def __init__(self, cfg, identity):
        self._base = cfg.base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=cfg.timeout_s)
        self._identity = identity
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self._session

    async def checkin(self, body: dict) -> dict:
        session = await self._get_session()
        url = f"{self._base}/device/checkin"
        headers = {"Authorization": f"Bearer {self._identity.secret}"}
        try:
            async with session.post(url, json=body, headers=headers) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = {}
                if resp.status >= 400:
                    err = (data or {}).get("error") or {}
                    raise CloudError(
                        err.get("message") or f"HTTP {resp.status}", resp.status, err.get("code")
                    )
                return data
        except (aiohttp.ClientError, OSError) as e:
            raise CloudError(f"can't reach {self._base}: {e}") from e
        except asyncio.TimeoutError as e:
            raise CloudError(f"timed out reaching {self._base}") from e

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
