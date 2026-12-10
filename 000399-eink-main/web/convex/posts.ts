import { paginationOptsValidator } from "convex/server";
import { v } from "convex/values";
import { internalMutation, internalQuery, mutation, query } from "./_generated/server";
import { passcodeMatches, requirePasscode } from "./passcode";

// Inky Impression 4.0" Spectra 6 (E640) panel resolution.
export const IMAGE_WIDTH = 600;
export const IMAGE_HEIGHT = 400;
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;

export const checkPasscode = query({
  args: { passcode: v.string() },
  handler: async (_ctx, { passcode }) => passcodeMatches(passcode),
});

export const generateUploadUrl = mutation({
  args: { passcode: v.string() },
  handler: async (ctx, { passcode }) => {
    requirePasscode(passcode);
    return await ctx.storage.generateUploadUrl();
  },
});

export const create = mutation({
  args: { passcode: v.string(), storageId: v.id("_storage") },
  handler: async (ctx, { passcode, storageId }) => {
    requirePasscode(passcode);
    const file = await ctx.db.system.get(storageId);
    if (!file || file.contentType !== "image/png" || file.size > MAX_IMAGE_BYTES) {
      await ctx.storage.delete(storageId);
      throw new Error("Expected a PNG image");
    }
    return await ctx.db.insert("posts", {
      storageId,
      width: IMAGE_WIDTH,
      height: IMAGE_HEIGHT,
    });
  },
});

/** History (newest first), or with archived: true the Archive (most recently archived first). */
export const list = query({
  args: { passcode: v.string(), archived: v.optional(v.boolean()), paginationOpts: paginationOptsValidator },
  handler: async (ctx, { passcode, archived, paginationOpts }) => {
    requirePasscode(passcode);
    const result = await ctx.db
      .query("posts")
      .withIndex("by_archivedAt", (q) => (archived ? q.gt("archivedAt", 0) : q.eq("archivedAt", undefined)))
      .order("desc")
      .paginate(paginationOpts);
    return {
      ...result,
      page: await Promise.all(
        result.page.map(async (post) => ({
          _id: post._id,
          _creationTime: post._creationTime,
          archivedAt: post.archivedAt ?? null,
          url: await ctx.storage.getUrl(post.storageId),
        })),
      ),
    };
  },
});

export const archive = mutation({
  args: { passcode: v.string(), id: v.id("posts") },
  handler: async (ctx, { passcode, id }) => {
    requirePasscode(passcode);
    if (await ctx.db.get(id)) await ctx.db.patch(id, { archivedAt: Date.now() });
  },
});

export const unarchive = mutation({
  args: { passcode: v.string(), id: v.id("posts") },
  handler: async (ctx, { passcode, id }) => {
    requirePasscode(passcode);
    if (await ctx.db.get(id)) await ctx.db.patch(id, { archivedAt: undefined });
  },
});

// The newest post that isn't archived. Public (like GET /latest) so the Raspberry Pis
// can subscribe to it over a websocket and hear about new posts immediately instead of
// polling. Archiving the newest post puts the previous one back on the frames.
export const latest = query({
  args: {},
  handler: async (ctx) => {
    const post = await ctx.db
      .query("posts")
      .withIndex("by_archivedAt", (q) => q.eq("archivedAt", undefined))
      .order("desc")
      .first();
    return post && { id: post._id, createdAt: post._creationTime };
  },
});

export const storageIdFor = internalQuery({
  args: { id: v.string() },
  handler: async (ctx, { id }) => {
    const postId = ctx.db.normalizeId("posts", id);
    const post = postId && (await ctx.db.get(postId));
    return post?.storageId ?? null;
  },
});

// Admin only (not callable from the website). Remove a post and its image:
//   npx convex run posts:remove '{"id": "<post id>"}' --prod
export const remove = internalMutation({
  args: { id: v.id("posts") },
  handler: async (ctx, { id }) => {
    const post = await ctx.db.get(id);
    if (!post) return;
    await ctx.storage.delete(post.storageId);
    await ctx.db.delete(id);
  },
});
