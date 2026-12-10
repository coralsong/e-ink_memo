# Wi‑Fi setup: architecture

Plug a frame in anywhere and give it Wi‑Fi from the website. You don't need a
monitor, keyboard or SSH.

## Pieces

```
 Website (web/, Vercel)                       Raspberry Pi                             Convex (web/convex)
 ──────────────────────                       ────────────                             ───────────────────
 Frames panel ─ SetupWizard ─ einkSetup.ts ─BLE─▶ einkd ble.py ─┐
                                                                ├ rpc.py ─▶ controller.py ─▶ NetworkManager
 phone on the frame's hotspot ── portal.html ─HTTP─▶ portal.py ─┘     │                     (keyfiles, hotspot, NAT)
                                                                      ├─▶ display.py ─▶ Inky panel ◀─ eink-frame.py
                                                                      └─▶ cloud.py ─HTTPS─▶ POST /device/checkin (http.ts)
 Frames panel ── useQuery/useMutation ──────────────────────────────────────────────────▶ devices.ts
```

- `device/einkd`: the provisioning daemon, a root systemd service on each Pi.
- `web/convex/devices.ts` and `http.ts`: device check-ins, pairing tokens
  and the frame list. All browser calls need the site passcode.
- `web/src/components/Devices.tsx` and `SetupWizard.tsx`: the **Frames** button
  in the editor's bottom bar.
- `scripts/eink-frame.py`: unchanged job (show the newest post). It now shares
  the panel with einkd (see below).

## Device state machine (`device/einkd/controller.py`)

| State | Entered when | Radios | Panel |
|---|---|---|---|
| `starting` | boot | none | untouched |
| `setup` | no internet after `boot_grace_s`; a connection attempt failed; Wi‑Fi lost for `offline_grace_s` | Bluetooth on; hotspot in **setup** mode (every DNS name resolves to the frame, so phones open its setup page) | QR to join the hotspot + "Connect to Wi‑Fi" |
| `connecting` | `connect` command | hotspot paused on a shared radio | "Connecting..." |
| `portal` | joined Wi‑Fi but the connectivity check was intercepted, or there's no internet | Bluetooth on; hotspot in **passthrough** mode (NAT to that network, on its channel) | QR to join the hotspot + "Sign in to Wi‑Fi" |
| `online` | connectivity check passes | Bluetooth + hotspot stay on for `setup_linger_s`, then off | handed back to eink-frame.py |

Connectivity check: `GET http://connectivitycheck.gstatic.com/generate_204`. An
empty 204 means `full`. Any other HTTP response means something intercepted
the request (`portal`). A network error means `none`.

A sign-in session that expires later (for example a hotel the next day) is
handled the same way. The frame goes `online → portal`, re-opens the hotspot and
shows "Sign-in needed".

## The hotspot

einkd runs `hostapd` and `dnsmasq` itself instead of NetworkManager's hotspot. On the
Pi's Broadcom chip, NetworkManager always advertises `WPA-PSK-SHA256` (and WPA3/SAE
unless PMF is off). iPhones pick those, and the chip's access point can't do them, so
iPhones fail with "Unable to join the network". hostapd advertises plain WPA2-PSK
(CCMP) only.

- **Setup mode, one radio:** the hotspot runs on `wlan0` itself, which NetworkManager
  stops managing for that time. There's no client connection to keep, and a virtual
  AP beside an idle client interface is fragile on this chip; its firmware crashes on
  trixie ([raspberrypi/linux#7092](https://github.com/raspberrypi/linux/issues/7092)).
  The network list comes from a scan taken just before the hotspot starts.
- **Passthrough mode** (sign-in pages) needs a client connection and the hotspot at the
  same time, so it uses the virtual `uap0` on the client's channel, with NAT (`nft`).
- With a USB adapter (`wlan1`), the hotspot always runs there.
- If hostapd is missing or fails, einkd falls back to NetworkManager's hotspot.
- The journal shows phones joining (`AP-STA-CONNECTED`) and getting addresses
  (`DHCPACK`).

To show the setup QR code again from the Pi itself, even while online:
`curl -X POST 'http://localhost/api/start-setup?minutes=10'`. Only the Pi can call
this; hotspot clients and the LAN get 403.

## Sharing the panel with eink-frame.py

- While `/run/einkd/hold` exists, einkd owns the panel and eink-frame.py
  doesn't draw. einkd creates the file before it draws a setup screen. It
  removes the file when there's nothing left to show (online and added), or when
  it stops.
- When the hold file disappears, eink-frame.py redraws the newest post even if
  that post was already on the panel.
- Both programs `flock()` `/run/einkd/panel.lock` around a refresh (about 30 s on
  the Spectra 6), so they never drive the panel at the same time.
- Both release the panel's GPIO lines and SPI device after every refresh. Inky
  otherwise keeps them until the process exits, which locks the other program out.
- eink-frame.py checks for the hold file at least every 5 s, even while it waits
  for live updates.
- einkd doesn't draw anything at boot when the frame comes straight online, so a
  normal boot costs no extra refreshes.

## Setup protocol

The same JSON messages go over Bluetooth and over `POST /api/rpc` on the frame's
local server (the hotspot page and the simulator use the HTTP route).

```
→ {"id":1,"cmd":"info"}                       ← {"id":1,"ok":true,"result":{device_id,name,fw,capabilities,status}}
→ {"id":2,"cmd":"scan","refresh":false}       ← {"id":2,"ok":true,"result":{"networks":[{ssid,signal,security,channel,band,in_use}]}}
→ {"id":3,"cmd":"connect","ssid":"Home","password":"…","identity":null,
   "security":"wpa-psk","hidden":false,"pairing_token":"…"}
                                              ← {"id":3,"ok":true,"result":{"attempt":4}}   (accepted; the result arrives as status)
→ {"id":4,"cmd":"status"}                     ← {"id":4,"ok":true,"result":{…status…}}
                                              ← {"event":"status","status":{state, attempt:{id,ssid,result,error}, portal, hotspot, cloud, …}}
errors:                                       ← {"id":3,"ok":false,"error":{"code":"invalid_password","message":"…"}}
```

`security` is one of `open`, `wpa-psk`, `sae`, `wpa-eap` (PEAP/MSCHAPv2) or
`owe`. If it's omitted, the frame uses the type from its last scan.

**Bluetooth GATT.** Service `09e90001-9e4f-4b29-a835-d6fade8a46b1`. The client
writes to RX `…0002` and subscribes to notifications on TX `…0003`. Each
message is UTF-8 JSON split into chunks of ≤160 bytes. Every chunk starts with
a header byte: `0x01` for the last chunk of a message, `0x00` otherwise. The
frame advertises as `Frame-XXXX`, the last four hex digits of its id.

## Convex

| | |
|---|---|
| `POST /device/checkin` (HTTP action) | The frame reports in when online and every 60 s. `Authorization: Bearer <device secret>`; the body has the device id, fw, Wi‑Fi info, an optional pairing token, and `local_setup: true` after someone configured its Wi‑Fi from right next to it. The response is `{claimed, name, pairing_error}`. |
| `devices:createPairing` (action) | One-time token, valid for 15 min. The wizard hands it to the frame over Bluetooth. |
| `devices:pairingStatus` (query) | The wizard subscribes to this. It flips to `linked` when the frame checks in with the token. |
| `devices:list` (query) | Added frames, plus frames that aren't added yet and checked in during the last 10 min ("found" banner). |
| `devices:add` (mutation) | Add a found frame. |
| `devices:rename`, `devices:remove` (mutations) | |

Tables: `devices` and `pairingTokens` in `web/convex/schema.ts`.

## Security model

- **Physical presence adds a frame.** A frame is added to the site when its Wi‑Fi
  was configured from right next to it: on its hotspot (WPA2, with the password
  only in the QR code on its panel) or over Bluetooth (range of a few meters,
  plus a pairing token from someone with the passcode). The frame then sends
  `local_setup: true`. The check-in endpoint is public, so a device that fakes
  this flag can put itself in the Frames list. That's harmless here: the list is
  informational, and every frame shows the newest post either way. Browser
  calls (list, add, rename, remove) need the site passcode.
- **Device secret.** Generated on first boot and stored in
  `/var/lib/einkd/state.json` (mode 0600). Convex stores only its SHA-256.
  Another device can't take over an added frame's id unless it also presents a
  fresh pairing token.
- **Local setup surface.** Bluetooth and the hotspot run only while the frame
  isn't online (plus the linger period). The hotspot is WPA2 with a random
  password shown on the panel. The local API answers only hotspot clients and
  localhost, so nobody on the LAN can reconfigure the frame later.
- **Wi‑Fi credentials** go to NetworkManager keyfiles (0600). They never appear
  on a command line and never leave the frame.
- **Known limitation.** The Bluetooth link isn't encrypted at the application
  layer, as with most consumer setup flows (e.g. Improv). Someone sniffing within
  radio range during setup could read the Wi‑Fi password. If that matters, add an
  ECDH key exchange (WebCrypto P-256 ↔ `cryptography`).
- WPA2-Enterprise profiles don't pin a CA certificate. Add `ca-cert` to the
  generated keyfile if your network requires server validation.
