"""einkd entrypoint.

  einkd run   [--config PATH]   run the provisioning daemon
  einkd reset [--config PATH]   forget Wi-Fi networks this daemon added + account link
  einkd info  [--config PATH]   print device id / hotspot details
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys

from .config import load_config


async def _run(cfg) -> None:
    from .cloud import CloudClient
    from .connectivity import Connectivity
    from .controller import Controller
    from .display import DisplayManager, PanelGuard, make_driver
    from .identity import Identity
    from .network import make_backend
    from .portal import PortalServer
    from .rpc import RpcHandler

    log = logging.getLogger("einkd")
    identity = Identity(cfg.device.state_dir, cfg.device.name_prefix, cfg.wifi.hotspot_password)
    net = make_backend(cfg)
    cloud = CloudClient(cfg.cloud, identity)
    controller = Controller(cfg, net, Connectivity(cfg.connectivity, net), cloud, identity)
    rpc = RpcHandler(controller)

    display = DisplayManager(
        make_driver(cfg.display.driver, cfg.display.saturation),
        cfg.display.rotate,
        cfg.display.show_idle_screen,
        PanelGuard(cfg.display.hold_file, cfg.display.lock_file),
    )
    controller.add_listener(display.on_status)

    if cfg.ble.enabled:
        from .ble import BleService

        ble = BleService(rpc, identity.ble_name, cfg.ble.chunk_size)
        controller.set_ble(ble)
        controller.add_listener(ble.on_status)

    portal = None
    if cfg.portal.enabled:
        portal = PortalServer(cfg, rpc, controller, net=net, display=display)
        await portal.start()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.ensure_future(controller.stop()))
        except NotImplementedError:  # pragma: no cover
            pass

    log.info("device %s (%s) starting, server %s", identity.device_id, identity.default_name, cfg.cloud.base_url)
    try:
        await controller.run()
    finally:
        if portal:
            await portal.stop()
        await cloud.close()
        await display.close()


async def _reset(cfg) -> None:
    from .identity import Identity
    from .network import make_backend

    await make_backend(cfg).forget_managed()
    Identity(cfg.device.state_dir, cfg.device.name_prefix, cfg.wifi.hotspot_password).reset()
    print("Forgot einkd Wi-Fi networks and the account link. Restart einkd to enter setup.")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="einkd")
    parser.add_argument("command", nargs="?", default="run", choices=["run", "reset", "info"])
    parser.add_argument("--config", "-c", default=None, help="TOML config file")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    cfg = load_config(args.config)
    if args.command == "run":
        asyncio.run(_run(cfg))
    elif args.command == "reset":
        asyncio.run(_reset(cfg))
    else:
        from .identity import Identity

        ident = Identity(cfg.device.state_dir, cfg.device.name_prefix, cfg.wifi.hotspot_password)
        json.dump(
            {
                "device_id": ident.device_id,
                "name": ident.default_name,
                "bluetooth_name": ident.ble_name,
                "hotspot_ssid": ident.hotspot_ssid,
                "hotspot_password": ident.hotspot_password,
                "server": cfg.cloud.base_url,
            },
            sys.stdout,
            indent=2,
        )
        print()


if __name__ == "__main__":
    main()
