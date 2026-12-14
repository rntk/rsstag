'use strict';

export const RANK_BATCH_SIZE = 25;
export const RANK_CONCURRENCY = 2;
export const DEFAULT_THRESHOLD = 70;

export function normalizeQuery(query) {
  return String(query || '')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ');
}

export function chunk(items, size) {
  const out = [];
  for (let i = 0; i < items.length; i += size) {
    out.push(items.slice(i, i + size));
  }
  return out;
}

export function missingPids(items, scores, failed) {
  return items
    .map((item) => String(item.pos))
    .filter((pid) => !scores.has(pid) && !(failed && failed.has(pid)));
}

/* Items whose cached score meets the threshold, best first; without a query, all items in date order. */
export function visibleItems(items, scores, threshold, hasQuery) {
  if (!hasQuery) {
    return items.map((item) => {
      delete item.relevance;
      return item;
    });
  }
  const shown = [];
  items.forEach((item) => {
    const score = scores.get(String(item.pos));
    if (typeof score === 'number' && score >= threshold) {
      item.relevance = score;
      shown.push(item);
    }
  });
  shown.sort((a, b) => b.relevance - a.relevance);
  return shown;
}

/* One page of the posts not yet marked read/unread; the page is clamped to the last one. */
export function pageWindow(items, handled, page, perPage) {
  const size = Math.max(1, Number(perPage) || 1);
  const left = items.filter((item) => !handled.has(String(item.pos)));
  const pages = Math.max(1, Math.ceil(left.length / size));
  const current = Math.min(Math.max(1, page), pages);
  const start = (current - 1) * size;
  return {
    items: left.slice(start, start + size),
    page: current,
    hasMore: current < pages,
    remaining: left.length,
  };
}

/* Feeds not yet selected, grouped by category title: [[category, feeds], ...] in input order. */
export function feedGroups(feeds, selected) {
  const groups = new Map();
  feeds.forEach((feed) => {
    if (selected.includes(feed.id)) return;
    const category = feed.category || '';
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(feed);
  });
  return [...groups.entries()];
}

export const HISTOGRAM_BINS = 10;

/* Ranked-post counts per score bucket: bucket i covers [i*w, (i+1)*w), the last one includes 100. */
export function scoreHistogram(items, scores, bins = HISTOGRAM_BINS) {
  const counts = new Array(bins).fill(0);
  const width = 100 / bins;
  items.forEach((item) => {
    const score = scores.get(String(item.pos));
    if (typeof score !== 'number' || Number.isNaN(score)) return;
    const clamped = Math.min(100, Math.max(0, score));
    counts[Math.min(bins - 1, Math.floor(clamped / width))] += 1;
  });
  return counts;
}
