"""Setup protocol shared by Bluetooth and the local HTTP portal.

Messages are JSON objects:

  request   {"id": 1, "cmd": "scan", ...params}
  response  {"id": 1, "ok": true, "result": {...}}
            {"id": 1, "ok": false, "error": {"code": "...", "message": "..."}}
  event     {"event": "status", "status": {...}}

Over Bluetooth each message is UTF-8 JSON split into chunks. Every chunk starts
with one header byte: 0x01 for the final chunk of a message, 0x00 otherwise.
"""

from __future__ import annotations

import json
import time
from typing import Callable, List, Optional

SERVICE_UUID = "09e90001-9e4f-4b29-a835-d6fade8a46b1"
RX_UUID = "09e90002-9e4f-4b29-a835-d6fade8a46b1"  # client -> device (write)
TX_UUID = "09e90003-9e4f-4b29-a835-d6fade8a46b1"  # device -> client (notify)

FLAG_FINAL = 0x01
PROTOCOL_VERSION = 1


class ProtocolError(Exception):
    pass


def encode_message(obj: dict, chunk_size: int = 160) -> List[bytes]:
    if chunk_size < 2:
        raise ValueError("chunk_size must be >= 2")
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    step = chunk_size - 1
    parts = [data[i : i + step] for i in range(0, len(data), step)] or [b""]
    last = len(parts) - 1
    return [bytes([FLAG_FINAL if i == last else 0x00]) + p for i, p in enumerate(parts)]


class Reassembler:
    def __init__(
        self,
        max_size: int = 16 * 1024,
        stale_after_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._buf = bytearray()
        self._last = 0.0
        self._max = max_size
        self._stale = stale_after_s
        self._clock = clock

    def feed(self, chunk: bytes) -> Optional[dict]:
        if not chunk:
            return None
        now = self._clock()
        if self._buf and now - self._last > self._stale:
            self._buf.clear()  # drop a half-received message from an old client
        self._last = now
        flags, payload = chunk[0], chunk[1:]
        self._buf += payload
        if len(self._buf) > self._max:
            self._buf.clear()
            raise ProtocolError("message too large")
        if not flags & FLAG_FINAL:
            return None
        data = bytes(self._buf)
        self._buf.clear()
        try:
            msg = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise ProtocolError(f"invalid JSON: {e}") from e
        if not isinstance(msg, dict):
            raise ProtocolError("message must be a JSON object")
        return msg
