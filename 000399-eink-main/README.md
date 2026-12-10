# 000399-eink
eink · Project Manager UUID: 0318B5E2-FBD9-45F9-A747-8E54F972844B

A drawing website (https://eink-opal.vercel.app, source in [`web/`](web/README.md))
posts 600 × 400 images to Convex. Each Raspberry Pi runs `scripts/eink-frame.py`,
which shows the newest post on its Inky Impression.

## Wi‑Fi setup without a screen or keyboard

Each Pi also runs `device/einkd`. A frame with no internet shows only a QR code
and **Connect to Wi‑Fi** on its panel.

- **Any phone:** scan the QR code with the camera. The phone joins the frame's
  own hotspot (`Frame-7F3A`), and a setup page opens by itself. Pick your Wi‑Fi,
  type the password, done. The frame joins, is added to the site automatically,
  and shows the newest drawing.
- **Hotel/café Wi‑Fi with a sign-in page:** the panel changes to a QR code and
  **Sign in to Wi‑Fi**. Scan it and the network's own sign-in page opens on
  your phone. Sign in there and the network lets **the frame** in. Expired
  sessions (the next day) are handled the same way.
- **Chrome/Edge (desktop, Android):** **Frames → Add frame → Connect with
  Bluetooth** does the same without joining the hotspot.
- Password, WPA3, WPA2-Enterprise (username + password) and hidden networks
  all work.

Once a frame is online and added, einkd hands the panel back to
`eink-frame.py`, which redraws the newest post. The two programs coordinate
through `/run/einkd/`, so they never refresh the panel at the same time. Design,
protocol and security: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Install on a Pi that already has the Inky set up (`scripts/enable-inky.sh`):

```sh
cd device
sudo ./deploy/install.sh --country US     # defaults: production Convex + eink-opal.vercel.app, Inky panel
journalctl -u einkd -f
```

### Automatic updates

Like the website on Vercel, the Pis follow `main`: a push reaches both within about
5 minutes, with no commands. `eink-update.timer` (root) fetches `origin/main` into
`/opt/eink/repo` with a read-only GitHub deploy key and applies only what changed:
einkd, `eink-frame.py` and `requirements.txt`, and the updater itself. Website-only
commits restart nothing. If a restarted service doesn't stay up, it rolls back and
skips that commit until a newer one arrives. It waits while Wi‑Fi setup is on screen.

```sh
journalctl -u eink-update            # what was applied
sudo systemctl start eink-update     # check now instead of waiting
sudo /opt/eink/repo/device/deploy/update.sh --force   # re-apply the current commit
```

One-time setup per Pi (see `device/deploy/setup-autoupdate.sh`): create a key with
`ssh-keygen -t ed25519 -N "" -f ~/eink-deploy-key`, add `~/eink-deploy-key.pub` to
the repo as a read-only deploy key (`gh repo deploy-key add`), then run
`sudo device/deploy/setup-autoupdate.sh ~/eink-deploy-key`.

Anyone who can push to `main` can run code as root on the frames. Keep that in mind
when granting push access.

Config: `/etc/einkd/config.toml` (see `device/config.example.toml`). To forget
the Wi‑Fi networks einkd added and start setup again:
`sudo /opt/einkd/venv/bin/python -m einkd reset -c /etc/einkd/config.toml && sudo systemctl restart einkd`.
With automatic updates on, the updater also keeps `~/eink-frame/eink-frame.py`
current, so nothing needs copying by hand.

The Pi 3B+'s single radio can run the hotspot and a Wi‑Fi connection only on the
same channel, and the hotspot drops for a moment while the frame joins a network.
That's fine for setup. A cheap USB Wi‑Fi adapter makes sign-in networks smoother,
and einkd uses it for the hotspot automatically.

### Try it without hardware

```sh
cd web && npx convex dev          # or CONVEX_AGENT_MODE=anonymous npx convex dev for a local backend
cd web && npm run dev             # http://localhost:5173 (passcode 0000 locally)
cd device && python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/python -m einkd run -c config.dev.toml
```

In **Frames → Add frame** choose **Use simulator** (shown on localhost).
Simulated networks: `Home WiFi` (`password123`), `Coffee Shop Guest` (sign-in
page; signs in after 25 s or `curl -X POST localhost:8080/dev/portal-login`),
`Office` (`alice` / `hunter2`, Enterprise), `Lab (no internet)` (`labpass123`),
and the hidden network `Secret Lab` (`hiddenpass`). The frame's own setup page
is at http://localhost:8080. Its panel is at http://localhost:8080/dev/screen.png.
`config.dev.toml` expects the local backend's HTTP actions at
`http://127.0.0.1:3211`. Change `[cloud] base_url` for a cloud dev deployment.

Tests: `cd device && .venv/bin/python -m unittest discover -s tests -t .`

## Inky Impression on Raspberry Pi

Hardware host: Raspberry Pi 3 Model B+ (`kihaahn`). Its LAN address was
`192.168.1.32` during setup; DHCP may change it.

Verified on this Pi: Inky 2.6.0 detects an Inky Impression 4.0-inch Spectra 6
(E640), 600 × 400 pixels. SPI and I²C are enabled. The first test returned
without a Python error but produced no image. After reseating the GPIO header,
the panel's BUSY signal responded during refresh and the user confirmed the
display works. EEPROM detection alone does not verify the physical panel.

Second host: `coralsong@coral.local`, another Raspberry Pi 3 Model B+, connected
to Coral’s iPhone hotspot. The Mac must be able to reach that network for SSH.
Inky 2.6.0 is installed in the same virtual environment, interfaces are enabled,
and auto-detection reports a 4.0-inch Spectra 6 (E640), 600 × 400. The greeting
test returned without an error; physical appearance is awaiting confirmation.
During testing, Coral reported `get_throttled=0x50005` (active undervoltage and
throttling), later `0x50000` (historical flags only). Check its power supply/cable
if updates fail or the Pi becomes unstable.

Use the [official Pimoroni library](https://github.com/pimoroni/inky).
The scripts detect the display from its EEPROM rather than assuming a panel size.

On the Pi, from a copy of this repository:

```sh
python3 -m venv --system-site-packages ~/.virtualenvs/pimoroni
PIP_CONFIG_FILE=/dev/null ~/.virtualenvs/pimoroni/bin/python -m pip install -r requirements.txt
sudo bash scripts/enable-inky.sh
sudo reboot
```

The configuration script backs up `/boot/firmware/config.txt`, enables I²C and
SPI, and adds Pimoroni's `spi0-0cs` overlay. It does not reboot automatically.
The Python environment uses Raspberry Pi OS's system packages without changing
system Python. The pip configuration override uses PyPI directly if piwheels
is unavailable.

After reconnecting, detect the panel without changing its image:

```sh
~/.virtualenvs/pimoroni/bin/python scripts/display-check.py
```

Refresh the physical panel with a greeting and colour swatches:

```sh
~/.virtualenvs/pimoroni/bin/python scripts/display-check.py --show
```

Wait for the refresh to finish. Successful driver execution needs a physical
visual check to confirm the panel looks correct. No service or automatic refresh
is installed.

## Showing posted drawings

`scripts/eink-frame.py` shows the newest post from the production Convex
deployment on the panel.

It keeps one websocket subscription to the Convex query `posts:latest`. Convex
sends a message only when a new post arrives, so a new drawing is noticed within
about a second. Function calls and data stay near zero, well inside the free plan.
A slow HTTP check runs every 10 minutes as a safety net. Each check is a
conditional request that returns an empty `304` when nothing has changed. The PNG
(typically 20–100 KB) is downloaded only for a new post. The ID of the image on
the panel is saved in `~/.local/state/eink-frame/state.json`, so a restart does not
download or refresh the same image again.

Live updates need the `convex` package in the Inky environment (it is in
`requirements.txt`). Without it, the program falls back to HTTP checks every 60
seconds.

Install the package on a Pi that is already set up:

```sh
PIP_CONFIG_FILE=/dev/null ~/.virtualenvs/pimoroni/bin/python -m pip install convex==0.8.1
```

Try it once without the panel, then once on the panel:

```sh
~/.virtualenvs/pimoroni/bin/python scripts/eink-frame.py --once --dry-run /tmp/latest.png
~/.virtualenvs/pimoroni/bin/python scripts/eink-frame.py --once
```

Run it at boot as a systemd service. Optional arguments are the Convex site URL and
the interval in seconds:

```sh
sudo bash scripts/install-frame-service.sh
journalctl -u eink-frame -f
```

To show an image again, stop the service, delete the state file, and start the
service.

Installed on both Pis on 2026-11-22: the service is enabled and polls production.
The repository is private, so the two scripts were copied to `~/eink-frame/` on
each Pi instead of cloned. Copy them again after changing them.
`kihaahn` refreshed its panel with a test post. `coralsong@coral.local` refreshed
with the newest post. On Coral's hotspot the Pi was reachable only over IPv6,
by `coral.local`.

einkd was installed on both Pis on 2026-12-06 from `~/einkd-src/` (a copy of
`device/`), and the updated `eink-frame.py` was copied to `~/eink-frame/`; the
previous one is kept as `eink-frame.py.bak-20261206`. Both are on Raspberry Pi
OS 13 (trixie). `kihaahn` is frame `235a1765` on Wi‑Fi; `coral` is frame
`58845c26`, on Ethernet at the time. Both booted straight to `online` and were
added under **Frames**. `convex==0.8.1` was installed in both Pimoroni environments,
so `eink-frame` now gets live updates instead of polling. `sudo` asks for a password on both Pis, so installs and
service restarts must be run by someone who knows it.
