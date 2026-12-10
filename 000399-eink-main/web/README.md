# Draw & Post website

React + TypeScript + Tailwind (Vite), with a Convex backend. Hosted on Vercel.

- Production: https://eink-opal.vercel.app
- Convex production: `canny-marten-581` (HTTP endpoints at https://canny-marten-581.convex.site)
- Convex dev: `decisive-dachshund-135`

The freehand layer is a [p5.js](https://p5js.org) sketch (`src/components/DrawingLayer.tsx`,
instance mode, loaded on demand). Posted images are flattened PNGs at 600 × 400, the Inky Impression 4.0" Spectra 6
(E640) resolution. The five pen colours are the driver's ink colours at its default
saturation, so strokes print as solid ink rather than dithered.

## Passcode

The gate is deliberately simple (not real security). The passcode is the Convex
`PASSCODE` environment variable and defaults to `0000` while unset:

```sh
npx convex env set PASSCODE <new-passcode> --prod
```

Browsers remember the passcode; after a change they will ask again.

## Develop

```sh
npm install
npm run convex   # pushes functions to the dev deployment and watches for changes
npm run dev      # in another terminal
```

## Deploy

```sh
npm run deploy   # convex deploy (production) + vercel deploy --prod
```

The Vercel project (`confusionlab/eink`) has `VITE_CONVEX_URL` set for production.
It is deployed from the CLI and is not connected to Git, so pushes do not deploy.

## Endpoints for the display

- `GET /latest` returns `{"id", "createdAt"}` with `ETag: "<id>"`, `304` when the
  `If-None-Match` header matches, and `204` when nothing has been posted.
- `GET /image?id=<id>` returns that post's PNG.

These endpoints are public, so anyone who knows the URL can read posted images.

- `POST /device/checkin`: the frames' Wi‑Fi setup daemon (`device/einkd`) reports in
  here, authenticated with a per-device secret. See `convex/devices.ts` and
  [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

## Frames (Wi‑Fi setup)

The **Frames** button lists the Pis. **Add frame** gives a new one Wi‑Fi over Web
Bluetooth (Chrome/Edge). Frames set up from a phone (QR code on the panel) are
added automatically, and any other online frame shows up with an **Add** button.
`/?setup` opens **Add frame** directly. On localhost the
wizard also offers **Use simulator**, which talks to `einkd -c config.dev.toml`
on port 8080 (override with `?sim=http://host:port`).

History has an archive button on each drawing (and in the enlarged view). Archived
drawings move to the Archive (the box button at the top of History), where they can be
restored. The frames show the newest drawing that isn't archived, so archiving the
current one puts the previous drawing back on the panels.

Remove a post permanently: `npx convex run posts:remove '{"id": "<post id>"}' --prod`
