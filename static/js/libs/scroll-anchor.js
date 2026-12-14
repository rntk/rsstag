'use strict';

/*
 * Keeps the post the reader is looking at fixed on screen while the posts list
 * changes around it (show/hide all, content arriving, images loading, re-sorting).
 * A pin holds until the reader scrolls/clicks/types, or until layout stays quiet.
 */

export const POST_SELECTOR = '[data-post-id]';
/* Dispatched on window by post iframes: their wheel/touch events never reach the page. */
export const FRAME_INPUT_EVENT = 'rsstag:frame-input';
const USER_INPUT = ['wheel', 'touchstart', 'keydown', 'mousedown', FRAME_INPUT_EVENT];
const QUIET_MS = 1500;
const MAX_PIN_MS = 10000;

/** Bottom edge of the sticky site header, i.e. the top of the readable viewport. */
export function viewportTop(doc = document) {
  const header = doc.getElementById('global_tools');
  if (!header) return 0;
  const rect = header.getBoundingClientRect();
  return rect.height > 0 && rect.bottom > 0 ? rect.bottom : 0;
}

/** First post whose bottom edge is below ``top``: the one being read. */
export function firstVisible(container, top) {
  for (const node of container.querySelectorAll(POST_SELECTOR)) {
    if (node.getBoundingClientRect().bottom > top) return node;
  }
  return null;
}

/** Post id, its successor (fallback if it disappears) and its viewport offset, at least ``minTop``. */
export function captureAnchor(node, minTop) {
  const next = node.nextElementSibling;
  return {
    id: node.dataset.postId,
    next: next && next.dataset ? next.dataset.postId : undefined,
    offset: Math.max(node.getBoundingClientRect().top, minTop),
  };
}

export function findPost(container, id) {
  if (id === undefined) return null;
  for (const node of container.querySelectorAll(POST_SELECTOR)) {
    if (node.dataset.postId === id) return node;
  }
  return null;
}

/** Scroll distance that puts the anchor back on its offset; null when the anchor is gone. */
export function anchorDelta(container, anchor) {
  const node = findPost(container, anchor.id) || findPost(container, anchor.next);
  return node ? node.getBoundingClientRect().top - anchor.offset : null;
}

export class ScrollAnchor {
  constructor(win = window) {
    this.win = win;
    this.container = null;
    this.anchor = null;
    this.observer = null;
    this.quietTimer = 0;
    this.maxTimer = 0;
    this.release = this.release.bind(this);
    this.restore = this.restore.bind(this);
  }

  get active() {
    return this.anchor !== null;
  }

  setContainer(container) {
    if (container !== this.container) this.release();
    this.container = container;
  }

  /** Pin ``node`` (default: the post at the top of the viewport); ``clampToTop`` brings its header into view. */
  pin(node = null, clampToTop = false) {
    if (!this.container) return;
    const top = viewportTop(this.win.document);
    const target = node || firstVisible(this.container, top);
    if (!target) return;
    this.anchor = captureAnchor(target, clampToTop ? top : -Infinity);
    this.watch();
    this.scheduleQuietRelease();
  }

  restore() {
    if (!this.anchor || !this.container) return;
    const delta = anchorDelta(this.container, this.anchor);
    if (delta === null) {
      this.release();
      return;
    }
    if (Math.abs(delta) >= 1) this.win.scrollBy(0, delta);
    this.scheduleQuietRelease();
  }

  release() {
    this.anchor = null;
    this.observer?.disconnect();
    this.observer = null;
    this.win.clearTimeout(this.quietTimer);
    this.win.clearTimeout(this.maxTimer);
    USER_INPUT.forEach((type) => this.win.removeEventListener(type, this.release, true));
  }

  watch() {
    if (this.observer) return;
    if (this.win.ResizeObserver) {
      this.observer = new this.win.ResizeObserver(this.restore);
      this.observer.observe(this.container);
    }
    USER_INPUT.forEach((type) =>
      this.win.addEventListener(type, this.release, { capture: true, passive: true })
    );
    this.maxTimer = this.win.setTimeout(this.release, MAX_PIN_MS);
  }

  scheduleQuietRelease() {
    this.win.clearTimeout(this.quietTimer);
    this.quietTimer = this.win.setTimeout(this.release, QUIET_MS);
  }
}
