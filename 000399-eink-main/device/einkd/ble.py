"""Bluetooth LE GATT service (BlueZ on the Pi, via `bless`) for Web Bluetooth setup."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from .protocol import RX_UUID, SERVICE_UUID, TX_UUID, ProtocolError, Reassembler, encode_message

log = logging.getLogger(__name__)


class BleService:
    def __init__(self, rpc, name: str, chunk_size: int = 160):
        self._rpc = rpc
        self._name = name
        self._chunk = chunk_size
        self._server = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._reassembler = Reassembler()
        self._send_lock = asyncio.Lock()
        self._pending_status: Optional[dict] = None

    async def start(self) -> None:
        if self._server is not None:
            return
        from bless import (  # imported lazily: optional dependency
            BlessServer,
            GATTAttributePermissions,
            GATTCharacteristicProperties,
        )

        self._loop = asyncio.get_running_loop()
        server = BlessServer(name=self._name, loop=self._loop)
        server.read_request_func = self._on_read
        server.write_request_func = self._on_write
        await server.add_new_service(SERVICE_UUID)
        await server.add_new_characteristic(
            SERVICE_UUID,
            RX_UUID,
            GATTCharacteristicProperties.write | GATTCharacteristicProperties.write_without_response,
            None,
            GATTAttributePermissions.writeable,
        )
        await server.add_new_characteristic(
            SERVICE_UUID,
            TX_UUID,
            GATTCharacteristicProperties.notify | GATTCharacteristicProperties.read,
            None,
            GATTAttributePermissions.readable,
        )
        await server.start()
        self._server = server
        log.info("Bluetooth advertising as %s", self._name)

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            await server.stop()
            log.info("Bluetooth stopped")

    # bless callbacks may arrive on another thread (CoreBluetooth); hop to our loop.
    def _on_read(self, characteristic, **kwargs):
        return characteristic.value

    def _on_write(self, characteristic, value, **kwargs):
        if str(characteristic.uuid).lower() != RX_UUID or self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._feed, bytes(value))

    def _feed(self, chunk: bytes) -> None:
        try:
            msg = self._reassembler.feed(chunk)
        except ProtocolError as e:
            asyncio.ensure_future(
                self._send({"id": None, "ok": False, "error": {"code": "bad_message", "message": str(e)}})
            )
            return
        if msg is not None:
            asyncio.ensure_future(self._handle(msg))

    async def _handle(self, msg: dict) -> None:
        await self._send(await self._rpc.dispatch(msg))

    async def _send(self, obj: dict) -> None:
        async with self._send_lock:
            for chunk in encode_message(obj, self._chunk):
                server = self._server
                if server is None:
                    return
                server.get_characteristic(TX_UUID).value = bytearray(chunk)
                server.update_value(SERVICE_UUID, TX_UUID)
                await asyncio.sleep(0.015)  # don't flood the notification queue

    def on_status(self, status: dict) -> None:
        # Coalesce bursts of status changes into one notification.
        if self._server is None:
            return
        first = self._pending_status is None
        self._pending_status = status
        if first:
            asyncio.get_running_loop().call_later(0.1, self._flush_status)

    def _flush_status(self) -> None:
        status, self._pending_status = self._pending_status, None
        if status is not None and self._server is not None:
            asyncio.ensure_future(self._send({"event": "status", "status": status}))
