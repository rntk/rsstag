/* global window, document, console, setTimeout, clearTimeout, confirm */
// Feed review page: pick feeds, then compare them, ask about them or rank them.
import { escapeHtml, fetchJson, postJson, readJsonScript } from './libs/anthology-common.js';
import { providerLabel } from './libs/source-grouping.js';
import {
  KINDS,
  METHOD_LABELS,
  categoriesOfProvider,
  filterCategories,
  isRunning,
  listProviders,
  renderHistory,
  renderPicker,
  renderReview,
  sourceKey,
} from './libs/feed-review-view.js';

const POLL_MS = 2000;
const SELECTION_KEY = 'compare-feeds-selection';

/** Sources handed over by the categories page when they don't fit in a URL. */
function takeStoredSelection() {
  try {
    const stored = window.sessionStorage.getItem(SELECTION_KEY);
    window.sessionStorage.removeItem(SELECTION_KEY);
    return JSON.parse(stored) || [];
  } catch (error) {
    console.error('Unusable stored selection', error);
    return [];
  }
}

const HINTS = {
  compare: 'Select at least two categories or feeds.',
  ask: 'The LLM searches and reads posts itself. Select sources to limit it, or none to use every feed.',
  rank: 'Scores every selected post against your request, then ranks posts and sources.',
};

export class FeedReviewPage {
  constructor(root, data) {
    this.root = root;
    this.categories = data.categories || [];
    this.reviews = data.reviews || [];
    this.limits = data.limits || { default: 50, max: 300 };
    this.current = data.current || null;
    const params = this.current?.params || {};
    this.kind = this.current?.kind || 'compare';
    this.selected = new Map();
    const linked = data.selected?.length ? data.selected : null;
    for (const item of params.sources || linked || takeStoredSelection()) {
      this.select(item.kind, item.id, item.provider);
    }
    this.provider = '';
    this.form = {
      query: params.query || '',
      limit: params.limit || this.limits.default,
      method: params.method || KINDS[this.kind].methods[0],
    };
    this.opened = new Set();
    this.ui = { metric: 'overlap', pair: null };
    this.timer = null;
  }

  init() {
    this.root.innerHTML = `
      <aside class="freview-sidebar">
        <input type="search" class="freview-filter" placeholder="Find a feed or category" aria-label="Find a feed or category" />
        <label class="freview-provider">Provider
          <select data-part="provider">
            <option value="">All providers</option>
            ${listProviders(this.categories)
              .map(
                (name) =>
                  `<option value="${escapeHtml(name)}">${escapeHtml(providerLabel(name))}</option>`
              )
              .join('')}
          </select>
        </label>
        <p>Select all:
          <button type="button" class="freview-link" data-action="all-feeds">feeds</button>
          <button type="button" class="freview-link" data-action="all-categories">categories</button></p>
        <p><span data-part="count"></span> <button type="button" class="freview-link" data-action="clear">Clear</button></p>
        <div data-part="picker"></div>
      </aside>
      <div class="freview-main">
        <form class="freview-form" data-part="form"></form>
        <div data-part="review" aria-live="polite"></div>
        <div data-part="history"></div>
      </div>`;
    this.root.addEventListener('click', (event) => this.onClick(event));
    this.root.addEventListener('change', (event) => this.onChange(event));
    this.root.addEventListener('submit', (event) => {
      event.preventDefault();
      this.submit();
    });
    this.root.querySelector('.freview-filter').addEventListener('input', () => this.drawPicker());
    // "toggle" does not bubble, so it is caught on the way down.
    this.part('picker').addEventListener(
      'toggle',
      (event) => {
        const id = event.target.dataset.category;
        if (event.target.open) {
          this.opened.add(id);
        } else {
          this.opened.delete(id);
        }
      },
      true
    );
    this.drawPicker();
    this.drawForm();
    this.drawReview();
    this.drawHistory();
    this.schedulePoll();
  }

  part(name) {
    return this.root.querySelector(`[data-part="${name}"]`);
  }

  // --- drawing -------------------------------------------------------------

  /** Categories left after the provider and title filters. */
  visibleCategories() {
    const needle = this.root.querySelector('.freview-filter').value;
    return filterCategories(categoriesOfProvider(this.categories, this.provider), needle);
  }

  drawPicker() {
    const needle = this.root.querySelector('.freview-filter').value;
    const categories = this.visibleCategories();
    const opened = needle.trim() ? new Set(categories.map((item) => item.id)) : this.opened;
    this.part('picker').innerHTML = renderPicker(categories, this.selected, opened);
    this.drawCount();
  }

  drawCount() {
    const visible = new Set();
    for (const category of this.visibleCategories()) {
      visible.add(sourceKey('category', category.id, category.provider));
      category.feeds.forEach((feed) => visible.add(sourceKey('feed', feed.id)));
    }
    const hidden = [...this.selected.keys()].filter((key) => !visible.has(key)).length;
    this.part('count').textContent =
      `${this.selected.size} selected` + (hidden ? ` (${hidden} not shown)` : '');
  }

  drawForm() {
    const kind = KINDS[this.kind];
    const tabs = Object.entries(KINDS)
      .map(
        ([name, item]) =>
          `<button type="button" class="freview-tab" data-action="kind" data-kind="${name}" aria-pressed="${name === this.kind}">${item.label}</button>`
      )
      .join('');
    const query =
      this.kind === 'compare'
        ? ''
        : `<textarea name="query" rows="3" required placeholder="${
            this.kind === 'ask'
              ? 'Which of these feeds publish original analysis, and which only repost news?'
              : 'Practical articles about databases with code examples'
          }" aria-label="${kind.label}">${escapeHtml(this.form.query)}</textarea>`;
    const limit =
      this.kind === 'ask'
        ? ''
        : `<label>Last posts from each <input name="limit" type="number" min="1" max="${this.limits.max}" value="${escapeHtml(this.form.limit)}" /></label>`;
    const method =
      kind.methods.length < 2
        ? ''
        : `<label>Judge with <select name="method">${kind.methods
            .map(
              (name) =>
                `<option value="${name}" ${name === this.form.method ? 'selected' : ''}>${METHOD_LABELS[name]}</option>`
            )
            .join('')}</select></label>`;
    this.part('form').innerHTML = `
      <div class="freview-tabs">${tabs}</div>
      <p class="freview-muted">${HINTS[this.kind]}</p>
      ${query}
      <div class="freview-form__row">${limit}${method}
        <button type="submit" class="freview-btn">${kind.label}</button>
        <span class="freview-warning" data-part="error" role="alert"></span>
      </div>`;
  }

  drawReview() {
    this.part('review').innerHTML = renderReview(this.current, this.ui);
  }

  drawHistory() {
    this.part('history').innerHTML = renderHistory(this.reviews);
  }

  showError(message) {
    this.part('error').textContent = message;
  }

  // --- events --------------------------------------------------------------

  onChange(event) {
    const field = event.target;
    if (field.dataset.kind && field.type === 'checkbox') {
      const { kind, id, provider } = field.dataset;
      if (field.checked) {
        this.select(kind, id, provider);
      } else {
        this.selected.delete(sourceKey(kind, id, provider));
      }
      this.drawCount();
    } else if (field.dataset.part === 'provider') {
      this.provider = field.value;
      this.drawPicker();
    } else if (field.name in this.form) {
      this.form[field.name] = field.value;
    }
  }

  onClick(event) {
    const button = event.target.closest('[data-action]');
    if (!button) {
      return;
    }
    const actions = {
      clear: () => {
        this.selected.clear();
        this.drawPicker();
      },
      'select-feeds': () =>
        this.selectFeeds(
          this.visibleCategories().filter((item) => item.id === button.dataset.category)
        ),
      'all-feeds': () => this.selectFeeds(this.visibleCategories()),
      'all-categories': () => this.selectCategories(this.visibleCategories()),
      kind: () => {
        this.kind = button.dataset.kind;
        this.form.method = KINDS[this.kind].methods[0];
        this.drawForm();
      },
      metric: () => {
        this.ui.metric = button.dataset.metric;
        this.drawReview();
      },
      pair: () => {
        this.ui.pair = Number(button.dataset.pair);
        this.drawReview();
        this.root.querySelector('.freview-pair')?.scrollIntoView?.({ block: 'nearest' });
      },
      retry: () => this.retry(),
      delete: () => this.remove(button.closest('tr').dataset.id),
    };
    actions[button.dataset.action]?.();
  }

  select(kind, id, provider) {
    const source = provider ? { kind, id, provider } : { kind, id };
    this.selected.set(sourceKey(kind, id, provider), source);
  }

  /** Tick every feed shown, instead of the categories holding them. */
  selectFeeds(categories) {
    for (const category of categories) {
      this.selected.delete(sourceKey('category', category.id, category.provider));
      category.feeds.forEach((feed) => this.select('feed', feed.id));
    }
    this.drawPicker();
  }

  /** Tick every category shown, instead of their separate feeds. */
  selectCategories(categories) {
    for (const category of categories) {
      if (category.id) {
        category.feeds.forEach((feed) => this.selected.delete(sourceKey('feed', feed.id)));
        this.select('category', category.id, category.provider);
      }
    }
    this.drawPicker();
  }

  // --- server --------------------------------------------------------------

  async submit() {
    this.showError('');
    try {
      const review = await postJson('/api/feed-reviews', {
        kind: this.kind,
        params: { ...this.form, sources: [...this.selected.values()] },
      });
      window.history.pushState(null, '', `/compare-feeds/${encodeURIComponent(review.id)}`);
      this.ui = { metric: 'overlap', pair: null };
      this.setCurrent(review);
    } catch (error) {
      this.showError(error.message);
    }
  }

  async retry() {
    this.showError('');
    try {
      this.setCurrent(
        await postJson(`/api/feed-reviews/${encodeURIComponent(this.current.id)}/retry`, {})
      );
    } catch (error) {
      this.showError(error.message);
    }
  }

  async remove(id) {
    if (!confirm('Delete this review?')) {
      return;
    }
    try {
      await fetchJson(`/api/feed-reviews/${encodeURIComponent(id)}`, { method: 'DELETE' });
    } catch (error) {
      this.showError(error.message);
      return;
    }
    this.reviews = this.reviews.filter((review) => review.id !== id);
    this.drawHistory();
    if (this.current?.id === id) {
      this.current = null;
      clearTimeout(this.timer);
      window.history.replaceState(null, '', '/compare-feeds/');
      this.drawReview();
    }
  }

  setCurrent(review) {
    this.current = review;
    const index = this.reviews.findIndex((item) => item.id === review.id);
    if (index < 0) {
      this.reviews.unshift(review);
    } else {
      this.reviews[index] = review;
    }
    this.drawReview();
    this.drawHistory();
    this.schedulePoll();
  }

  schedulePoll() {
    clearTimeout(this.timer);
    if (isRunning(this.current)) {
      this.timer = setTimeout(() => this.poll(this.current.id), POLL_MS);
    }
  }

  async poll(id) {
    let review = null;
    try {
      review = await fetchJson(`/api/feed-reviews/${encodeURIComponent(id)}`);
    } catch (error) {
      this.showError(`Can't refresh the result: ${error.message}`);
    }
    if (this.current?.id !== id) {
      return; // another review was opened meanwhile
    }
    if (review) {
      this.showError('');
      this.setCurrent(review);
    } else {
      this.schedulePoll();
    }
  }
}

export function initFeedReview() {
  const root = document.getElementById('feed-review-app');
  const data = readJsonScript('feed-review-data');
  if (!root || !data) {
    return null;
  }
  const page = new FeedReviewPage(root, data);
  page.init();
  window.addEventListener('popstate', () => window.location.reload());
  return page;
}
