import { v } from "convex/values";
import { internal } from "./_generated/api";
import type { Doc, Id } from "./_generated/dataModel";
import { action, internalMutation, mutation, query } from "./_generated/server";
import { requirePasscode } from "./passcode";

// Wi-Fi setup for the Pis (device/einkd). See docs/ARCHITECTURE.md.
//
// A frame is "linked" (shown in the Frames list) once it was set up from right
// next to it: Wi-Fi configured on its hotspot page (whose password is only on
// its screen) or over Bluetooth, or someone with the passcode adds it from the
// "found" list.

const MIN = 60_000;
const PAIRING_TTL = 15 * MIN;
const DISCOVERY_WINDOW = 10 * MIN;
export const CHECKIN_INTERVAL_S = 60;

export async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function randomToken(): string {
  const bytes = new Uint8Array(24);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function publicDevice(d: Doc<"devices">) {
  return {
    id: d.deviceId,
    shortId: d.deviceId.slice(-4).toUpperCase(),
    name: d.name,
    linked: d.linked,
    linkedAt: d.linkedAt ?? null,
    lastSeen: d.lastSeen,
    ssid: d.ssid ?? null,
    signal: d.signal ?? null,
    fw: d.fw ?? null,
    model: d.model ?? null,
    localIps: d.localIps,
  };
}

async function deviceById(ctx: { db: any }, deviceId: string): Promise<Doc<"devices"> | null> {
  return await ctx.db
    .query("devices")
    .withIndex("by_deviceId", (q: any) => q.eq("deviceId", deviceId))
    .unique();
}

const linkPatch = (now: number) => ({ linked: true, linkedAt: now });

// ----- website ------------------------------------------------------------------

/** Linked devices, plus unlinked ones that checked in recently ("found" devices). */
export const list = query({
  args: { passcode: v.string() },
  handler: async (ctx, { passcode }) => {
    requirePasscode(passcode);
    const linked = await ctx.db
      .query("devices")
      .withIndex("by_linked_lastSeen", (q) => q.eq("linked", true))
      .take(200);
    const unlinked = await ctx.db
      .query("devices")
      .withIndex("by_linked_lastSeen", (q) => q.eq("linked", false).gt("lastSeen", Date.now() - DISCOVERY_WINDOW))
      .order("desc")
      .take(20);
    return {
      devices: linked.map(publicDevice).sort((a, b) => a.name.localeCompare(b.name)),
      unlinked: unlinked.map((d) => ({ id: d.deviceId, shortId: d.deviceId.slice(-4).toUpperCase(), name: d.name, lastSeen: d.lastSeen })),
      checkinIntervalS: CHECKIN_INTERVAL_S,
    };
  },
});

export const createPairing = action({
  args: { passcode: v.string() },
  handler: async (ctx, { passcode }): Promise<{ token: string; pairingId: Id<"pairingTokens">; expiresAt: number }> => {
    requirePasscode(passcode);
    const token = randomToken();
    const expiresAt = Date.now() + PAIRING_TTL;
    const pairingId: Id<"pairingTokens"> = await ctx.runMutation(internal.devices.insertPairing, {
      tokenHash: await sha256(token),
      expiresAt,
    });
    return { token, pairingId, expiresAt };
  },
});

export const insertPairing = internalMutation({
  args: { tokenHash: v.string(), expiresAt: v.number() },
  handler: async (ctx, args) => await ctx.db.insert("pairingTokens", args),
});

/** The website watches this while the device connects; it flips to "linked" on check-in. */
export const pairingStatus = query({
  args: { passcode: v.string(), pairingId: v.id("pairingTokens") },
  handler: async (ctx, { passcode, pairingId }) => {
    requirePasscode(passcode);
    const row = await ctx.db.get(pairingId);
    if (!row) return { status: "unknown" as const, device: null };
    if (row.usedAt && row.deviceId) {
      const d = await deviceById(ctx, row.deviceId);
      return { status: "linked" as const, device: d ? publicDevice(d) : null };
    }
    // expiresAt is compared on the client too, since queries don't rerun as time passes.
    return { status: "pending" as const, expiresAt: row.expiresAt, device: null };
  },
});

/** Add a frame from the "found" list (online, not yet added). */
export const add = mutation({
  args: { passcode: v.string(), deviceId: v.string() },
  handler: async (ctx, { passcode, deviceId }) => {
    requirePasscode(passcode);
    const device = await deviceById(ctx, deviceId);
    if (!device) throw new Error("Frame not found");
    if (!device.linked) await ctx.db.patch(device._id, linkPatch(Date.now()));
    return publicDevice({ ...device, linked: true });
  },
});

export const rename = mutation({
  args: { passcode: v.string(), deviceId: v.string(), name: v.string() },
  handler: async (ctx, { passcode, deviceId, name }) => {
    requirePasscode(passcode);
    const trimmed = name.trim().slice(0, 60);
    if (!trimmed) throw new Error("Name can't be empty");
    const d = await deviceById(ctx, deviceId);
    if (!d || !d.linked) throw new Error("Device not found");
    await ctx.db.patch(d._id, { name: trimmed });
  },
});

/** Remove from the Frames list. It keeps its Wi-Fi and appears under "found" while online. */
export const remove = mutation({
  args: { passcode: v.string(), deviceId: v.string() },
  handler: async (ctx, { passcode, deviceId }) => {
    requirePasscode(passcode);
    const d = await deviceById(ctx, deviceId);
    if (d) await ctx.db.patch(d._id, { linked: false, linkedAt: undefined });
  },
});

// ----- device check-in (called from the HTTP action in http.ts) --------------------

type CheckinResult = { status: number; body: Record<string, unknown> };

export const checkin = internalMutation({
  args: {
    deviceId: v.string(),
    secretHash: v.string(),
    tokenHash: v.optional(v.string()),
    nameHint: v.optional(v.string()),
    model: v.optional(v.string()),
    fw: v.optional(v.string()),
    ssid: v.optional(v.string()),
    signal: v.optional(v.number()),
    localIps: v.array(v.string()),
    localSetup: v.boolean(),
  },
  handler: async (ctx, a): Promise<CheckinResult> => {
    const now = Date.now();

    let pairingError: string | null = null;
    let token: Doc<"pairingTokens"> | null = null;
    if (a.tokenHash) {
      const row = await ctx.db
        .query("pairingTokens")
        .withIndex("by_tokenHash", (q) => q.eq("tokenHash", a.tokenHash!))
        .unique();
      if (!row) pairingError = "invalid";
      else if (row.usedAt && row.deviceId !== a.deviceId) pairingError = "used";
      else if (!row.usedAt && row.expiresAt <= now) pairingError = "expired";
      else token = row;
    }

    let device = await deviceById(ctx, a.deviceId);
    if (device && device.secretHash !== a.secretHash) {
      // A re-flashed device has a new secret. Accept it while unlinked, or with a
      // valid pairing token (someone with the passcode is setting it up right now).
      if (device.linked && !token) {
        return {
          status: 409,
          body: { error: { code: "device_secret_mismatch", message: "This device is already added. Set it up again from the website." } },
        };
      }
    }

    const tokenNow = token !== null && !token.usedAt;
    const linkNow = !device?.linked && (tokenNow || a.localSetup);
    const fields = {
      secretHash: a.secretHash,
      model: a.model,
      fw: a.fw,
      ssid: a.ssid,
      signal: a.signal,
      localIps: a.localIps,
      lastSeen: now,
      ...(linkNow ? linkPatch(now) : {}),
    };
    if (device) {
      await ctx.db.patch(device._id, fields);
    } else {
      const name = a.nameHint?.trim() || `Frame ${a.deviceId.slice(-4).toUpperCase()}`;
      await ctx.db.insert("devices", { deviceId: a.deviceId, name, linked: false, ...fields });
    }
    if (tokenNow) await ctx.db.patch(token!._id, { usedAt: now, deviceId: a.deviceId });
    device = await deviceById(ctx, a.deviceId);

    return {
      status: 200,
      body: { claimed: device!.linked, name: device!.name, pairing_error: pairingError, checkin_interval_s: CHECKIN_INTERVAL_S },
    };
  },
});
