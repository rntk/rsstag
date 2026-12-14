/* global console, document, window */
'use strict';
import rsstag_utils from '../libs/rsstag_utils.js';
import {
  TOPICS_MESSAGES,
  TOPICS_MISSING,
  TOPICS_PENDING,
  TOPICS_READY,
  canvasPage,
  mergeUpdatedPosts,
  pidsWithStatus,
  samePids,
  topicsSummary,
} from '../libs/posts-search-canvas.js';
import { syncGlobalToolsOffset } from './feed-canvas.js';

const URLS = {
  canvas: '/api/posts-search/canvas',
  topics: '/api/posts-search/topics',
};
/** Ranking publishes after every batch; wait for it to settle before reloading. */
const RELOAD_DELAY_MS = 400;
const POLL_INTERVAL_MS = 5000;
const FOLD_STORAGE_KEY = 'posts_search_canvas_filters_folded';

function postJSON(url, body) {
  return rsstag_utils.fetchJSON(url, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

/** @returns {boolean} */
function readFolded() {
  try {
    return window.localStorage.getItem(FOLD_STORAGE_KEY) === '1';
  } catch (error) {
    console.warn('Unable to read the filters fold state.', error);
    return false;
  }
}

/** @param {boolean} folded */
function writeFolded(folded) {
  try {
    window.localStorage.setItem(FOLD_STORAGE_KEY, folded ? '1' : '0');
  } catch (error) {
    console.warn('Unable to save the filters fold state.', error);
  }
}

/** @param {string} tag @param {string} className @param {string} [text] */
function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** @param {Record<string, any>} post @param {number} index */
function renderHeader(post, index) {
  const header = element('header', 'canvas-post__header');
  const info = element('div', '');
  const relevance = typeof post.relevance === 'number' ? ` · ${Math.round(post.relevance)}%` : '';
  info.append(element('p', 'canvas-post__number', `Post ${index + 1}${relevance}`));
  const title = element('h2', '');
  if (post.url) {
    const link = element('a', '', post.title);
    link.href = post.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    title.append(link);
  } else {
    title.textContent = post.title;
  }
  info.append(title);
  if (post.feed_title) info.append(element('p', 'canvas-post__feed', post.feed_title));
  const toggle = element(
    'button',
    'canvas-post__read-toggle',
    `Mark ${post.read ? 'unread' : 'read'}`
  );
  toggle.type = 'button';
  toggle.dataset.postReadToggle = '';
  toggle.setAttribute('aria-pressed', String(Boolean(post.read)));
  header.append(info, toggle);
  return header;
}

/** @param {Record<string, any>} post */
function renderBody(post) {
  const sentences = Array.isArray(post.sentences) ? post.sentences : [];
  if (post.topics_status !== TOPICS_READY || !sentences.length) {
    const status = post.topics_status || TOPICS_MISSING;
    return element(
      'p',
      `canvas-post__empty posts-search-canvas__post-status is-${status}`,
      TOPICS_MESSAGES[status] || TOPICS_MESSAGES[TOPICS_MISSING]
    );
  }
  const text = element('div', 'canvas-post__text');
  sentences.forEach((sentence) => {
    const span = element('span', 'canvas-sentence', sentence.text);
    span.dataset.sentenceNumber = String(sentence.number);
    text.append(span);
  });
  return text;
}

/** @param {Record<string, any>} post @param {number} index */
export function renderCanvasPost(post, index) {
  const article = element('article', `canvas-post${post.read ? ' is-read' : ''}`);
  article.dataset.postId = String(post.post_id);
  article.append(renderHeader(post, index), renderBody(post));
  return article;
}

/**
 * Canvas for posts search results. Implements the `showPosts` contract of the
 * search panel's storage, shows one page of results at a time and keeps topic
 * generation for the page's posts going until every post is processed.
 */
export default class PostsSearchCanvasView {
  /** @param {import('./feed-canvas.js').FeedCanvas} canvas */
  constructor(canvas) {
    this.canvas = canvas;
    this.items = [];
    this.page = 1;
    /** @type {string[]} */
    this.pids = [];
    /** @type {Array<Record<string, any>>} */
    this.posts = [];
    this.generation = 0;
    this.reloadTimer = 0;
    this.pollTimer = 0;
    this.container = document.getElementById('canvas_posts');
    this.topicsLabel = document.querySelector('[data-search-canvas-topics]');
    this.generateButton = document.querySelector('[data-search-canvas-generate]');
    this.pageLabel = document.querySelector('[data-search-canvas-page-label]');
  }

  init() {
    document.querySelectorAll('[data-search-canvas-page]').forEach((button) => {
      button.addEventListener('click', () => {
        this.page += button.getAttribute('data-search-canvas-page') === 'next' ? 1 : -1;
        this.reload();
      });
    });
    this.generateButton?.addEventListener('click', () => this.generateTopics());
    this.initFold();
    const header = document.querySelector('.posts-search-canvas__header');
    if (header && typeof window.ResizeObserver !== 'undefined') {
      new window.ResizeObserver(() => syncGlobalToolsOffset()).observe(header);
    }
  }

  /** Lets the filter rows fold away, remembering the choice across visits. */
  initFold() {
    const button = document.querySelector('[data-search-canvas-fold]');
    if (!button) return;
    this.setFolded(button, readFolded());
    button.addEventListener('click', () => {
      const folded = button.getAttribute('aria-expanded') === 'true';
      this.setFolded(button, folded);
      writeFolded(folded);
    });
  }

  /** @param {Element} button @param {boolean} folded */
  setFolded(button, folded) {
    document
      .querySelector('[data-search-canvas-header]')
      ?.classList.toggle('is-folded', folded);
    button.setAttribute('aria-expanded', String(!folded));
    button.textContent = folded ? 'Filters ▾' : 'Filters ▴';
  }

  /** Search panel storage contract. @param {object[]} items @param {boolean} resetPage */
  showPosts(items, resetPage) {
    this.items = items;
    if (resetPage) this.page = 1;
    window.clearTimeout(this.reloadTimer);
    this.reloadTimer = window.setTimeout(() => this.reload(), RELOAD_DELAY_MS);
  }

  reload() {
    const view = canvasPage(this.items, this.page, window.rss_settings?.posts_on_page);
    this.page = view.page;
    this.renderPager(view.pages);
    const pids = view.items.map((item) => String(item.pos));
    const relevance = new Map(view.items.map((item) => [String(item.pos), item.relevance]));
    if (samePids(pids, this.pids)) {
      this.applyRelevance(relevance);
      return;
    }
    this.pids = pids;
    this.loadPage(pids, relevance);
  }

  /** @param {number} pages */
  renderPager(pages) {
    if (this.pageLabel) this.pageLabel.textContent = `${this.page} / ${pages}`;
    document.querySelectorAll('[data-search-canvas-page]').forEach((button) => {
      const next = button.getAttribute('data-search-canvas-page') === 'next';
      button.disabled = next ? this.page >= pages : this.page <= 1;
    });
  }

  /** @param {string[]} pids @param {Map<string, number|undefined>} relevance */
  async loadPage(pids, relevance) {
    const generation = ++this.generation;
    window.clearTimeout(this.pollTimer);
    if (!pids.length) {
      this.render([], true);
      return;
    }
    this.setTopicsLabel('Loading topics…');
    try {
      const posts = await this.fetchCanvasPosts(pids);
      if (generation !== this.generation) return;
      posts.forEach((post) => {
        post.relevance = relevance.get(String(post.post_id));
      });
      this.render(posts, true);
    } catch (error) {
      console.error('Unable to load posts search canvas.', error);
      if (generation === this.generation) this.setTopicsLabel(error.message, true);
    }
  }

  /** @param {string[]} pids @returns {Promise<Array<Record<string, any>>>} */
  async fetchCanvasPosts(pids) {
    const resp = await postJSON(URLS.canvas, { pids });
    if (!resp.data) throw new Error(resp.error || 'Can`t load posts topics');
    return resp.data.posts;
  }

  /** @param {Map<string, number|undefined>} relevance */
  applyRelevance(relevance) {
    const changed = this.posts.some(
      (post) => post.relevance !== relevance.get(String(post.post_id))
    );
    if (!changed) return;
    this.posts.forEach((post) => {
      post.relevance = relevance.get(String(post.post_id));
    });
    this.render(this.posts, false);
  }

  /** @param {Array<Record<string, any>>} posts @param {boolean} resetView */
  render(posts, resetView) {
    this.posts = posts;
    if (this.container) {
      const articles = posts.map((post, index) => renderCanvasPost(post, index));
      if (!articles.length) {
        articles.push(
          element('div', 'canvas-post canvas-post__empty', 'No posts match this search.')
        );
      }
      this.container.replaceChildren(...articles);
    }
    this.canvas.setPosts(posts, resetView);
    this.renderTopicsBar();
    this.schedulePoll();
  }

  renderTopicsBar() {
    const missing = pidsWithStatus(this.posts, TOPICS_MISSING).length;
    this.setTopicsLabel(topicsSummary(this.posts));
    if (!this.generateButton) return;
    this.generateButton.hidden = missing === 0;
    this.generateButton.textContent = `Generate topics for ${missing} post${missing === 1 ? '' : 's'}`;
  }

  /** @param {string} text @param {boolean} [isError] */
  setTopicsLabel(text, isError = false) {
    if (!this.topicsLabel) return;
    this.topicsLabel.textContent = text;
    this.topicsLabel.classList.toggle('is-error', isError);
  }

  async generateTopics() {
    const pids = pidsWithStatus(this.posts, TOPICS_MISSING);
    if (!pids.length || !this.generateButton) return;
    const generation = this.generation;
    this.generateButton.disabled = true;
    try {
      const resp = await postJSON(URLS.topics, { pids });
      if (!resp.data) throw new Error(resp.error || 'Can`t start topics generation');
      if (generation !== this.generation) return;
      const queued = new Set(resp.data.queued.map(String));
      this.posts.forEach((post) => {
        if (queued.has(String(post.post_id))) post.topics_status = TOPICS_PENDING;
      });
      this.render(this.posts, false);
    } catch (error) {
      console.error('Unable to start topics generation.', error);
      this.setTopicsLabel(error.message, true);
    } finally {
      this.generateButton.disabled = false;
    }
  }

  schedulePoll() {
    window.clearTimeout(this.pollTimer);
    if (!pidsWithStatus(this.posts, TOPICS_PENDING).length) return;
    this.pollTimer = window.setTimeout(() => this.pollPending(), POLL_INTERVAL_MS);
  }

  async pollPending() {
    const generation = this.generation;
    const pids = pidsWithStatus(this.posts, TOPICS_PENDING);
    try {
      const updates = await this.fetchCanvasPosts(pids);
      if (generation !== this.generation) return;
      const merged = mergeUpdatedPosts(this.posts, updates);
      if (merged) {
        this.render(merged, false);
        return;
      }
    } catch (error) {
      console.error('Unable to refresh topics status.', error);
    }
    if (generation === this.generation) this.schedulePoll();
  }
}
