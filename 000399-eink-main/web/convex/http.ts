import { httpRouter } from "convex/server";
import { api, internal } from "./_generated/api";
import { httpAction } from "./_generated/server";
import { sha256 } from "./devices";

const http = httpRouter();

// GET /latest -> {"id": "...", "createdAt": 1234} (tiny), or 204 if nothing posted.
// Supports If-None-Match, so a device polling with the last ETag gets an empty 304
// until a new image is posted.
http.route({
  path: "/latest",
  method: "GET",
  handler: httpAction(async (ctx, request) => {
    const latest = await ctx.runQuery(api.posts.latest, {});
    if (!latest) return new Response(null, { status: 204, headers: { "Cache-Control": "no-cache" } });
    const etag = `"${latest.id}"`;
    const headers = { ETag: etag, "Cache-Control": "no-cache" };
    if (request.headers.get("If-None-Match") === etag) {
      return new Response(null, { status: 304, headers });
    }
    return new Response(JSON.stringify(latest), {
      status: 200,
      headers: { ...headers, "Content-Type": "application/json" },
    });
  }),
});

// GET /image?id=<post id> -> the PNG for that post. Posts never change, so it is cacheable forever.
http.route({
  path: "/image",
  method: "GET",
  handler: httpAction(async (ctx, request) => {
    const id = new URL(request.url).searchParams.get("id") ?? "";
    const storageId = await ctx.runQuery(internal.posts.storageIdFor, { id });
    const blob = storageId && (await ctx.storage.get(storageId));
    if (!blob) return new Response("Not found", { status: 404 });
    return new Response(blob, {
      status: 200,
      headers: {
        "Content-Type": "image/png",
        "Cache-Control": "public, max-age=31536000, immutable",
      },
    });
  }),
});

// POST /device/checkin: the Pis (device/einkd) report in when online and every
// minute after. Authorization: Bearer <secret the device generated on first boot>.
http.route({
  path: "/device/checkin",
  method: "POST",
  handler: httpAction(async (ctx, request) => {
    const json = (status: number, body: unknown) =>
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
    const auth = /^Bearer ([A-Za-z0-9_-]{32,128})$/.exec(request.headers.get("Authorization") ?? "");
    if (!auth) return json(401, { error: { code: "unauthorized", message: "Missing device secret." } });
    let body: Record<string, unknown>;
    try {
      const parsed: unknown = await request.json();
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error();
      body = parsed as Record<string, unknown>;
    } catch {
      return json(400, { error: { code: "invalid_json", message: "Body must be a JSON object." } });
    }
    const deviceId = body.device_id;
    if (typeof deviceId !== "string" || !/^[a-z0-9-]{4,64}$/.test(deviceId)) {
      return json(400, { error: { code: "invalid_params", message: "Invalid device_id." } });
    }
    const text = (value: unknown, max: number) => (typeof value === "string" && value ? value.slice(0, max) : undefined);
    const network = body.network && typeof body.network === "object" ? (body.network as Record<string, unknown>) : {};
    const token = text(body.pairing_token, 128);
    const result = await ctx.runMutation(internal.devices.checkin, {
      deviceId,
      secretHash: await sha256(auth[1]),
      tokenHash: token ? await sha256(token) : undefined,
      nameHint: text(body.name_hint, 60),
      model: text(body.model, 60),
      fw: text(body.fw, 30),
      ssid: text(network.ssid, 64),
      signal: typeof network.signal === "number" && Number.isFinite(network.signal) ? Math.round(network.signal) : undefined,
      localIps: Array.isArray(network.local_ips)
        ? network.local_ips.filter((ip): ip is string => typeof ip === "string" && ip.length <= 64).slice(0, 16)
        : [],
      localSetup: body.local_setup === true,
    });
    return json(result.status, result.body);
  }),
});

export default http;
