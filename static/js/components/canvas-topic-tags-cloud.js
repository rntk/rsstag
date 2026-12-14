/* global AbortController, clearTimeout, console, document, fetch, setTimeout, window */

import { TOPIC_TAGS_ENDPOINT, normalizeTopicPath } from './topic-tags.js';

const DEFAULT_CARD_WIDTH = 260;
const DEFAULT_CARD_HEIGHT = 140;

/**
 * Compute zoom-aware screen scalars for the floating tags cloud.
 *
 * Mirrors the screen-space font scaling of topic card titles when zoomed out
 * (`scale < 1`) and lets both card and tag typography grow smoothly up to a
 * ceiling when zoomed in (`scale > 1`).
 *
 * @param {number} scale
 * @returns {{cardScale: number, fontScale: number}}
 */
export function tagCloudScale(scale) {
  const safeScale = Number.isFinite(scale) && scale > 0 ? scale : 1;
  const cardScale = Math.min(1.5, Math.max(1, safeScale));
  const fontScale = Math.min(1.6, safeScale < 1 ? 1.25 - 0.25 * safeScale : safeScale);
  return { cardScale, fontScale };
}

/**
 * Compute screen-space coordinates for the tags cloud beside the post column,
 * aligned to the hovered topic's vertical band and sticky while a tall topic
 * scrolls past the viewport edges.
 *
 * @param {{
 *   layout: {top: number, height: number},
 *   x: number,
 *   y: number,
 *   scale: number,
 *   postsLeft: number,
 *   cardWidth: number,
 *   cardHeight: number,
 *   viewportWidth: number,
 *   viewportHeight: number,
 *   gap?: number,
 *   padding?: number
 * }} params
 * @returns {{left: number, top: number}}
 */
export function computeTagCloudPosition({
  layout,
  x,
  y,
  scale,
  postsLeft,
  cardWidth,
  cardHeight,
  viewportWidth,
  viewportHeight,
  gap = 16,
  padding = 12,
}) {
  const postsLeftScreen = x + postsLeft * scale;
  const topicTopScreen = y + layout.top * scale;
  const topicBottomScreen = y + (layout.top + layout.height) * scale;

  const maxLeft = Math.max(padding, viewportWidth - cardWidth - padding);
  const idealLeft = postsLeftScreen - gap - cardWidth;
  const left = Math.min(Math.max(idealLeft, padding), maxLeft);

  const minTop = padding;
  const maxTop = Math.max(padding, viewportHeight - cardHeight - padding);
  let top = topicTopScreen;
  if (topicBottomScreen - topicTopScreen > cardHeight) {
    const stickyMax = Math.max(topicTopScreen, topicBottomScreen - cardHeight);
    top = Math.min(Math.max(topicTopScreen, minTop), stickyMax);
  }
  top = Math.min(Math.max(top, minTop), maxTop);

  return { left: Math.round(left), top: Math.round(top) };
}

/**
 * Map a normalized TF-IDF weight in `[0, 1]` to a visual tier.
 *
 * @param {number} weight
 * @returns {'high'|'mid'|'low'}
 */
function weightTier(weight) {
  if (weight >= 0.67) return 'high';
  if (weight >= 0.33) return 'mid';
  return 'low';
}

class CanvasTopicTagsCloud {
  /**
   * @param {{
   *   root: HTMLElement,
   *   getTransform: () => {x: number, y: number, scale: number},
   *   getPostsLeft: () => number,
   *   onHide?: () => void,
   *   endpoint?: string,
   *   fetchDelayMs?: number,
   *   hideDelayMs?: number,
   *   limit?: number
   * }} options
   */
  constructor({
    root,
    getTransform,
    getPostsLeft,
    onHide,
    endpoint = TOPIC_TAGS_ENDPOINT,
    fetchDelayMs = 90,
    hideDelayMs = 180,
    limit = 24,
  }) {
    this.root = root;
    this.getTransform = getTransform;
    this.getPostsLeft = getPostsLeft;
    this.onHide = onHide;
    this.endpoint = endpoint;
    this.fetchDelayMs = fetchDelayMs;
    this.hideDelayMs = hideDelayMs;
    this.limit = limit;

    /** @type {Map<string, {tags: Array<Record<string, unknown>>, sentences_count: number}>} */
    this.cache = new Map();
    this.activeLayout = null;
    this.activeKey = '';
    this.requestId = 0;
    this.fetchTimer = 0;
    this.hideTimer = 0;
    this.fetchController = null;
    this.isPointerInside = false;

    this.element = this.createElement();
    this.root?.appendChild(this.element);
  }

  /** @returns {HTMLElement} */
  createElement() {
    const aside = document.createElement('aside');
    aside.className = 'canvas-topic-tags-cloud';
    aside.setAttribute('aria-label', 'Topic tags cloud');
    aside.hidden = true;

    const header = document.createElement('div');
    header.className = 'canvas-topic-tags-cloud__header';

    const kicker = document.createElement('p');
    kicker.className = 'canvas-topic-tags-cloud__kicker';
    kicker.textContent = 'Topic tags';

    const title = document.createElement('h3');
    title.className = 'canvas-topic-tags-cloud__title';

    header.append(kicker, title);

    const status = document.createElement('p');
    status.className = 'canvas-topic-tags-cloud__status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');

    const list = document.createElement('div');
    list.className = 'canvas-topic-tags-cloud__list';

    aside.append(header, status, list);

    aside.addEventListener('mouseenter', () => {
      this.clearHideTimer();
      this.isPointerInside = true;
    });
    aside.addEventListener('mouseleave', () => {
      this.isPointerInside = false;
      this.scheduleHide();
    });

    return aside;
  }

  clearFetchTimer() {
    if (this.fetchTimer) {
      clearTimeout(this.fetchTimer);
      this.fetchTimer = 0;
    }
  }

  clearHideTimer() {
    if (this.hideTimer) {
      clearTimeout(this.hideTimer);
      this.hideTimer = 0;
    }
  }

  abortPendingFetch() {
    if (this.fetchController) {
      this.fetchController.abort();
      this.fetchController = null;
    }
  }

  /** @param {object} layout @returns {string} */
  cacheKey(layout) {
    const topic = normalizeTopicPath(layout?.node?.path || '');
    const postId = String(layout?.postId || '');
    const run = Array.isArray(layout?.run) ? layout.run.join(',') : '';
    return `${topic}\u0000${postId}\u0000${run}`;
  }

  /** @param {string} message @param {boolean} [isError] */
  setStatus(message, isError = false) {
    const status = this.element.querySelector('.canvas-topic-tags-cloud__status');
    if (!status) return;
    status.textContent = message;
    status.classList.toggle('is-error', isError);
  }

  /**
   * Show and position the floating tags cloud for a hovered topic layout.
   *
   * @param {object} layout
   * @param {string} accentColor
   * @returns {void}
   */
  showForLayout(layout, accentColor) {
    if (!layout || !this.root) return;
    this.clearHideTimer();
    const key = this.cacheKey(layout);
    if (this.activeKey === key && !this.element.hidden) {
      this.updatePosition();
      return;
    }

    this.clearFetchTimer();
    this.abortPendingFetch();

    this.activeLayout = layout;
    this.activeKey = key;
    this.element.style.setProperty('--topic-color', accentColor || '#4e584b');

    const title = this.element.querySelector('.canvas-topic-tags-cloud__title');
    if (title) title.textContent = String(layout.node?.name || layout.node?.path || '');

    this.element.hidden = false;
    this.updatePosition();

    const cached = this.cache.get(key);
    if (cached) {
      this.renderPayload(cached);
      this.updatePosition();
      return;
    }

    const list = this.element.querySelector('.canvas-topic-tags-cloud__list');
    list?.replaceChildren();
    this.setStatus('Loading tags…');
    this.updatePosition();

    const requestId = (this.requestId += 1);
    const topic = normalizeTopicPath(layout.node?.path || '');
    const postIds = layout.postId
      ? [String(layout.postId)]
      : [...(layout.node?.posts?.keys?.() || [])].map(String);
    const sentenceNumbers = Array.isArray(layout.run) ? [...layout.run] : [];

    const runFetch = () => {
      this.fetchTimer = 0;
      this.loadTags({ requestId, key, topic, postIds, sentenceNumbers });
    };

    if (this.fetchDelayMs <= 0) {
      runFetch();
    } else {
      this.fetchTimer = setTimeout(runFetch, this.fetchDelayMs);
    }
  }

  /**
   * @param {{
   *   requestId: number,
   *   key: string,
   *   topic: string,
   *   postIds: string[],
   *   sentenceNumbers: number[]
   * }} params
   * @returns {Promise<void>}
   */
  async loadTags({ requestId, key, topic, postIds, sentenceNumbers }) {
    if (requestId !== this.requestId || this.activeKey !== key) return;
    if (!topic || postIds.length === 0) {
      this.setStatus('No posts for this topic.');
      this.updatePosition();
      return;
    }

    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    this.fetchController = controller;

    try {
      const payloadBody = {
        topic,
        post_ids: postIds,
        mode: 'cloud',
        limit: this.limit,
      };
      if (sentenceNumbers.length > 0) {
        payloadBody.sentence_numbers = sentenceNumbers;
      }

      const response = await fetch(this.endpoint, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payloadBody),
        ...(controller ? { signal: controller.signal } : {}),
      });
      const payload = await response.json();
      if (requestId !== this.requestId || this.activeKey !== key) return;
      if (!response.ok || !payload?.data) {
        throw new Error(payload?.error || 'Unable to load topic tags.');
      }

      const data = {
        tags: Array.isArray(payload.data.tags) ? payload.data.tags : [],
        sentences_count: Number.isFinite(payload.data.sentences_count)
          ? payload.data.sentences_count
          : 0,
      };
      this.cache.set(key, data);
      this.renderPayload(data);
      this.updatePosition();
    } catch (error) {
      if (error?.name === 'AbortError') return;
      if (requestId !== this.requestId || this.activeKey !== key) return;
      console.error('Unable to load topic tags cloud.', error);
      this.setStatus(error instanceof Error ? error.message : 'Unable to load topic tags.', true);
      this.updatePosition();
    } finally {
      if (this.fetchController === controller) {
        this.fetchController = null;
      }
    }
  }

  /** @param {{tags: Array<Record<string, unknown>>, sentences_count: number}} data */
  renderPayload(data) {
    const list = this.element.querySelector('.canvas-topic-tags-cloud__list');
    if (!list) return;
    list.replaceChildren();

    const tags = Array.isArray(data?.tags) ? data.tags : [];
    if (tags.length === 0) {
      this.setStatus('No distinctive tags found.');
      return;
    }

    this.setStatus('');
    tags.forEach((tag) => {
      const name = String(tag?.tag || '');
      if (!name) return;
      const weight = Number.isFinite(tag?.weight)
        ? Math.min(1, Math.max(0, Number(tag.weight)))
        : 0.5;
      const link = document.createElement('a');
      link.className = 'canvas-topic-tags-cloud__tag';
      link.href =
        typeof tag?.url === 'string' && tag.url ? tag.url : `/tag-info/${encodeURIComponent(name)}`;
      link.textContent = name;
      link.style.setProperty('--tag-weight', String(weight));
      link.dataset.weightTier = weightTier(weight);

      const count = Number.isFinite(tag?.count) ? Number(tag.count) : 0;
      const tfidf = Number.isFinite(tag?.tfidf) ? Number(tag.tfidf).toFixed(2) : null;
      const details = [`${count} ${count === 1 ? 'sentence' : 'sentences'}`];
      if (tfidf !== null) details.push(`TF-IDF ${tfidf}`);
      link.title = `${name} (${details.join(' · ')})`;

      list.appendChild(link);
    });
  }

  scheduleHide() {
    this.clearHideTimer();
    this.hideTimer = setTimeout(() => {
      this.hideTimer = 0;
      if (!this.isPointerInside) {
        this.hide();
      }
    }, this.hideDelayMs);
  }

  hide() {
    this.clearHideTimer();
    this.clearFetchTimer();
    this.abortPendingFetch();
    this.requestId += 1;
    this.activeLayout = null;
    this.activeKey = '';
    this.isPointerInside = false;
    this.element.hidden = true;
    this.onHide?.();
  }

  clearCache() {
    this.cache.clear();
  }

  updatePosition() {
    if (this.element.hidden || !this.activeLayout || !this.root) return;
    const { x, y, scale } = this.getTransform();
    const { cardScale, fontScale } = tagCloudScale(scale);

    this.element.style.setProperty('--tag-cloud-card-zoom', String(cardScale));
    this.element.style.setProperty('--tag-cloud-font-zoom', String(fontScale));

    const cardWidth = this.element.offsetWidth || Math.round(DEFAULT_CARD_WIDTH * cardScale);
    const cardHeight = this.element.offsetHeight || DEFAULT_CARD_HEIGHT;
    const viewportWidth = this.root.clientWidth || window.innerWidth || 1024;
    const viewportHeight = this.root.clientHeight || window.innerHeight || 768;
    const postsLeft = Number(this.getPostsLeft?.() || 0);

    const { left, top } = computeTagCloudPosition({
      layout: this.activeLayout,
      x,
      y,
      scale,
      postsLeft,
      cardWidth,
      cardHeight,
      viewportWidth,
      viewportHeight,
    });
    this.element.style.left = `${left}px`;
    this.element.style.top = `${top}px`;
  }
}

export { CanvasTopicTagsCloud };
