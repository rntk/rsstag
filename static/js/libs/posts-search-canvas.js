'use strict';

export const TOPICS_READY = 'ready';
export const TOPICS_PENDING = 'pending';
export const TOPICS_MISSING = 'missing';
export const TOPICS_FAILED = 'failed';

/** Message shown in place of sentences when a post has no topics yet. */
export const TOPICS_MESSAGES = {
  [TOPICS_MISSING]: 'Topics have not been generated for this post yet.',
  [TOPICS_PENDING]: 'Generating topics…',
  [TOPICS_FAILED]: 'Topics could not be generated for this post.',
};

/** One page of search result items; the page is clamped to the last one. */
export function canvasPage(items, page, perPage) {
  const size = Math.max(1, Number(perPage) || 1);
  const pages = Math.max(1, Math.ceil(items.length / size));
  const current = Math.min(Math.max(1, page), pages);
  const start = (current - 1) * size;
  return { items: items.slice(start, start + size), page: current, pages };
}

/** @param {string[]} left @param {string[]} right */
export function samePids(left, right) {
  return left.length === right.length && left.every((pid, index) => pid === right[index]);
}

/** Post ids of the canvas posts in the given topics status. */
export function pidsWithStatus(posts, status) {
  return posts.filter((post) => post.topics_status === status).map((post) => String(post.post_id));
}

/** Text for the topics bar: how many posts have topics and what is still missing. */
export function topicsSummary(posts) {
  if (!posts.length) return '';
  const ready = pidsWithStatus(posts, TOPICS_READY).length;
  const parts = [`topics for ${ready}/${posts.length} posts`];
  const pending = pidsWithStatus(posts, TOPICS_PENDING).length;
  const failed = pidsWithStatus(posts, TOPICS_FAILED).length;
  if (pending) parts.push(`${pending} generating`);
  if (failed) parts.push(`${failed} failed`);
  return parts.join(' · ');
}

/**
 * Replace posts with fresher copies by id, keeping the read state the reader
 * may have changed meanwhile. Returns null when no topics status changed.
 */
export function mergeUpdatedPosts(posts, updates) {
  const byId = new Map(updates.map((post) => [String(post.post_id), post]));
  let changed = false;
  const merged = posts.map((post) => {
    const update = byId.get(String(post.post_id));
    if (!update || update.topics_status === post.topics_status) return post;
    changed = true;
    return { ...update, read: post.read, relevance: post.relevance };
  });
  return changed ? merged : null;
}
