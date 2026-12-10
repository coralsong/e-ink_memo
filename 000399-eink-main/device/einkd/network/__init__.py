from __future__ import annotations

from .base import NetworkBackend, WifiError, WifiNetwork


def make_backend(cfg) -> NetworkBackend:
    if cfg.wifi.backend == "fake":
        from .fake import FakeNetwork

        return FakeNetwork(cfg.wifi)
    if cfg.wifi.backend == "nmcli":
        from .nmcli import NmcliNetwork

        return NmcliNetwork(cfg.wifi)
    raise ValueError(f"unknown wifi.backend {cfg.wifi.backend!r}")


__all__ = ["NetworkBackend", "WifiError", "WifiNetwork", "make_backend"]
