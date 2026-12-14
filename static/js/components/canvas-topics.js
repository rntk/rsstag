/* global console, document, window */
'use strict';
import rsstag_utils from '../libs/rsstag_utils.js';
import {
  TOPICS_MISSING,
  TOPICS_PENDING,
  pidsWithStatus,
  topicsSummary,
} from '../libs/posts-search-canvas.js';

const URLS = {
  canvas: '/api/posts-search/canvas',
  topics: '/api/posts-search/topics',
};
/** The posts-search API accepts at most this many post ids per request. */
const MAX_PIDS_PER_REQUEST = 100;
const POLL_INTERVAL_MS = 5000;

/** @param {string} url @param {object} body */
function postJSON(url, body) {
  return rsstag_utils.fetchJSON(url, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

/** @param {string[]} items @param {number} size @returns {string[][]} */
export function chunk(items, size) {
  const chunks = [];
  for (let start = 0; start < items.length; start += size) {
    chunks.push(items.slice(start, start + size));
  }
  return chunks;
}

/**
 * Topics generation for the `/canvas` page: a button that queues grouping for
 * the posts shown without topics, then reloads the page once they are ready.
 */
export default class CanvasTopicsControl {
  /** @param {Array<Record<string, any>>} [posts] defaults to `window.canvasPosts` */
  constructor(posts = window.canvasPosts) {
    this.posts = Array.isArray(posts) ? posts : [];
    this.label = document.querySelector('[data-canvas-topics]');
    this.button = document.querySelector('[data-canvas-generate]');
    this.pollTimer = 0;
  }

  init() {
    if (!this.button) return;
    this.button.addEventListener('click', () => this.generate());
    this.render();
    this.schedulePoll();
  }

  /** @param {string} text @param {boolean} [isError] */
  setLabel(text, isError = false) {
    if (!this.label) return;
    this.label.textContent = text;
    this.label.classList.toggle('is-error', isError);
  }

  render() {
    const missing = pidsWithStatus(this.posts, TOPICS_MISSING).length;
    const anyMissingOrPending = missing > 0 || pidsWithStatus(this.posts, TOPICS_PENDING).length > 0;
    this.setLabel(anyMissingOrPending ? topicsSummary(this.posts) : '');
    if (!this.button) return;
    this.button.hidden = missing === 0;
    this.button.textContent = `Generate topics for ${missing} post${missing === 1 ? '' : 's'}`;
  }

  async generate() {
    const pids = pidsWithStatus(this.posts, TOPICS_MISSING);
    if (!pids.length || !this.button) return;
    this.button.disabled = true;
    try {
      const queued = new Set();
      for (const part of chunk(pids, MAX_PIDS_PER_REQUEST)) {
        const resp = await postJSON(URLS.topics, { pids: part });
        if (!resp.data) throw new Error(resp.error || 'Can`t start topics generation');
        resp.data.queued.forEach((pid) => queued.add(String(pid)));
      }
      this.posts.forEach((post) => {
        if (queued.has(String(post.post_id))) post.topics_status = TOPICS_PENDING;
      });
      this.render();
      this.schedulePoll();
    } catch (error) {
      console.error('Unable to start topics generation.', error);
      this.setLabel(error.message, true);
    } finally {
      this.button.disabled = false;
    }
  }

  schedulePoll() {
    window.clearTimeout(this.pollTimer);
    if (!pidsWithStatus(this.posts, TOPICS_PENDING).length) return;
    this.pollTimer = window.setTimeout(() => this.poll(), POLL_INTERVAL_MS);
  }

  /** Reloads once none of the awaited posts is still generating. */
  async poll() {
    const pending = pidsWithStatus(this.posts, TOPICS_PENDING);
    try {
      const updates = [];
      for (const part of chunk(pending, MAX_PIDS_PER_REQUEST)) {
        const resp = await postJSON(URLS.canvas, { pids: part });
        if (!resp.data) throw new Error(resp.error || 'Can`t load topics status');
        updates.push(...resp.data.posts);
      }
      const stillPending = updates.filter((post) => post.topics_status === TOPICS_PENDING);
      if (!stillPending.length) {
        window.location.reload();
        return;
      }
    } catch (error) {
      console.error('Unable to refresh topics status.', error);
    }
    this.schedulePoll();
  }
}
