import { defineSchema, defineTable } from "convex/server";
import { v } from "convex/values";

export default defineSchema({
  posts: defineTable({
    storageId: v.id("_storage"),
    width: v.number(),
    height: v.number(),
    // Set when moved out of History into the Archive. Archived posts aren't shown on the frames.
    archivedAt: v.optional(v.number()),
  }).index("by_archivedAt", ["archivedAt"]),

  // Raspberry Pis running device/einkd. They check in over POST /device/checkin.
  devices: defineTable({
    deviceId: v.string(),
    secretHash: v.string(), // SHA-256 of the secret the device generated on first boot
    name: v.string(),
    linked: v.boolean(), // added to the site: set up from next to it (hotspot page or Bluetooth), or added from "found"
    linkedAt: v.optional(v.number()),
    model: v.optional(v.string()),
    fw: v.optional(v.string()),
    ssid: v.optional(v.string()),
    signal: v.optional(v.number()),
    localIps: v.array(v.string()),
    lastSeen: v.number(),
  })
    .index("by_deviceId", ["deviceId"])
    .index("by_linked_lastSeen", ["linked", "lastSeen"]),

  // One-time tokens the website hands a device over Bluetooth. When the device
  // reaches the server and presents its token, it is linked automatically.
  pairingTokens: defineTable({
    tokenHash: v.string(),
    expiresAt: v.number(),
    usedAt: v.optional(v.number()),
    deviceId: v.optional(v.string()),
  }).index("by_tokenHash", ["tokenHash"]),
});
