'use strict';
import React from 'react';
import rsstag_utils from '../libs/rsstag_utils.js';
import {
  DEFAULT_THRESHOLD,
  RANK_BATCH_SIZE,
  RANK_CONCURRENCY,
  chunk,
  feedGroups,
  missingPids,
  normalizeQuery,
  scoreHistogram,
  visibleItems,
} from '../libs/posts-search.js';

const URLS = {
  filter: '/api/posts-search/filter',
  rank: '/api/posts-search/rank',
  tagsSearch: '/tags-search',
};

function postJSON(url, body) {
  return rsstag_utils.fetchJSON(url, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export default class PostsSearchPanel extends React.Component {
  constructor(props) {
    super(props);
    this.state = {
      tags: [],
      categories: [],
      feeds: [],
      tagInput: '',
      suggestions: [],
      mode: 'and',
      read: props.defaultRead || 'unread',
      query: '',
      threshold: DEFAULT_THRESHOLD,
      loading: false,
      total: 0,
      loaded: 0,
      ranked: 0,
      toRank: 0,
      failed: 0,
      shown: 0,
      histogram: [],
      error: '',
      searched: false,
    };
    this.items = [];
    this.activeQuery = '';
    // query -> Map(pid -> percent); kept for the page lifetime so the slider never re-asks.
    this.scoreCache = new Map();
    this.failedCache = new Map();
    this.generation = 0;
    this.suggestTimer = null;
  }

  componentWillUnmount() {
    clearTimeout(this.suggestTimer);
  }

  scoresFor(query) {
    if (!this.scoreCache.has(query)) {
      this.scoreCache.set(query, new Map());
      this.failedCache.set(query, new Set());
    }
    return { scores: this.scoreCache.get(query), failed: this.failedCache.get(query) };
  }

  addTag(raw) {
    const tag = String(raw || '').trim();
    if (!tag || this.state.tags.includes(tag)) {
      this.setState({ tagInput: '', suggestions: [] });
      return;
    }
    this.setState({ tags: [...this.state.tags, tag], tagInput: '', suggestions: [] });
  }

  removeTag(tag) {
    this.setState({ tags: this.state.tags.filter((t) => t !== tag) });
  }

  addSource(kind, id) {
    if (!id || this.state[kind].includes(id)) return;
    this.setState({ [kind]: [...this.state[kind], id] });
  }

  removeSource(kind, id) {
    this.setState({ [kind]: this.state[kind].filter((item) => item !== id) });
  }

  sourceTitle(kind, id) {
    const found = (this.props[kind] || []).find((item) => item.id === id);
    return found ? found.title : id;
  }

  onTagInput(value) {
    this.setState({ tagInput: value });
    clearTimeout(this.suggestTimer);
    if (!value.trim()) {
      this.setState({ suggestions: [] });
      return;
    }
    this.suggestTimer = setTimeout(() => this.fetchSuggestions(value.trim()), 250);
  }

  fetchSuggestions(value) {
    rsstag_utils
      .fetchJSON(URLS.tagsSearch, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: `req=${encodeURIComponent(value)}`,
      })
      .then((resp) => {
        if (this.state.tagInput.trim() !== value) return;
        this.setState({ suggestions: (resp.data || []).map((item) => item.tag) });
      })
      .catch((err) => console.log('Can`t fetch tag suggestions', err));
  }

  onTagKeyDown(ev) {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      this.addTag(this.state.tagInput);
    } else if (ev.key === 'Backspace' && !this.state.tagInput && this.state.tags.length) {
      this.removeTag(this.state.tags[this.state.tags.length - 1]);
    }
  }

  onSubmit(ev) {
    ev.preventDefault();
    if (this.state.tagInput.trim()) {
      this.addTag(this.state.tagInput);
    }
    this.search();
  }

  search() {
    const generation = ++this.generation;
    const tags = this.state.tagInput.trim()
      ? [...new Set([...this.state.tags, this.state.tagInput.trim()])]
      : this.state.tags;
    this.setState({ loading: true, ranked: 0, toRank: 0, failed: 0, error: '', searched: true });
    postJSON(URLS.filter, {
      tags,
      categories: this.state.categories,
      feeds: this.state.feeds,
      mode: this.state.mode,
      read: this.state.read,
    })
      .then((resp) => {
        if (generation !== this.generation) return;
        if (!resp.data) {
          this.setState({ loading: false, error: resp.error || 'Can`t load posts' });
          return;
        }
        this.items = resp.data.posts;
        this.activeQuery = normalizeQuery(this.state.query);
        this.setState({ total: resp.data.total, loaded: this.items.length });
        this.renderPosts(true, resp.data.highlight_words ?? tags);
        if (this.activeQuery) {
          this.rankItems(generation, this.activeQuery);
        } else {
          this.setState({ loading: false });
        }
      })
      .catch((err) => {
        console.log('Can`t load posts', err);
        if (generation === this.generation) {
          this.setState({ loading: false, error: 'Can`t load posts' });
        }
      });
  }

  rankItems(generation, query) {
    const { scores, failed } = this.scoresFor(query);
    failed.clear();
    const batches = chunk(missingPids(this.items, scores, failed), RANK_BATCH_SIZE);
    const toRank = batches.reduce((n, batch) => n + batch.length, 0);
    this.setState({ ranked: 0, toRank, failed: 0 });
    if (!batches.length) {
      this.setState({ loading: false });
      return;
    }
    let next = 0;
    const worker = () => {
      if (generation !== this.generation || next >= batches.length) {
        return Promise.resolve();
      }
      const batch = batches[next++];
      return this.rankBatch(generation, query, batch).then(worker);
    };
    const workers = [];
    for (let i = 0; i < Math.min(RANK_CONCURRENCY, batches.length); i++) {
      workers.push(worker());
    }
    Promise.all(workers).then(() => {
      if (generation === this.generation) {
        this.setState({ loading: false });
      }
    });
  }

  rankBatch(generation, query, pids) {
    const { scores, failed } = this.scoresFor(query);
    return postJSON(URLS.rank, { query, pids })
      .then((resp) => {
        if (!resp.data) {
          pids.forEach((pid) => failed.add(pid));
          this.setState({ error: resp.error || 'Can`t rank posts' });
        } else {
          Object.entries(resp.data.scores).forEach(([pid, score]) => scores.set(pid, score));
          resp.data.failed.forEach((pid) => failed.add(pid));
        }
      })
      .catch((err) => {
        console.log('Can`t rank posts', err);
        pids.forEach((pid) => failed.add(pid));
        this.setState({ error: 'Can`t rank posts' });
      })
      .then(() => {
        if (generation !== this.generation) return;
        this.setState((st) => ({ ranked: st.ranked + pids.length, failed: failed.size }));
        this.renderPosts(false);
      });
  }

  /** @param {boolean} resetPage @param {string[]} [filterWords] */
  renderPosts(resetPage, filterWords) {
    const { scores } = this.scoresFor(this.activeQuery);
    const shown = visibleItems(this.items, scores, this.state.threshold, !!this.activeQuery);
    this.props.storage.showPosts(shown, resetPage, filterWords);
    const histogram = this.activeQuery ? scoreHistogram(this.items, scores) : [];
    this.setState({ shown: shown.length, histogram });
  }

  onThreshold(value) {
    this.setState({ threshold: Number(value) }, () => this.renderPosts(false));
  }

  /* Posts per relevance bucket, aligned with the slider track; buckets at/above the threshold are highlighted. */
  renderHistogram() {
    const { histogram, threshold } = this.state;
    const max = Math.max(0, ...histogram);
    const width = 100 / (histogram.length || 1);
    return (
      <div className="posts-search__histogram" aria-hidden={!max}>
        {histogram.map((count, i) => {
          const from = Math.round(i * width);
          const to = i === histogram.length - 1 ? 100 : Math.round((i + 1) * width) - 1;
          const active = from + width > threshold;
          return (
            <div
              key={from}
              className={'posts-search__histogram-bin' + (active ? ' is-active' : '')}
              title={`${from}–${to}%: ${count} post${count === 1 ? '' : 's'}`}
            >
              <div
                className="posts-search__histogram-bar"
                style={{ height: max && count ? `${Math.max(8, (count / max) * 100)}%` : 0 }}
              />
            </div>
          );
        })}
      </div>
    );
  }

  renderChip(key, title, label, onRemove) {
    return (
      <span className="posts-search__tag" key={key}>
        {label}
        <button type="button" className="posts-search__tag-remove" title={title} onClick={onRemove}>
          ×
        </button>
      </span>
    );
  }

  renderTags() {
    return this.state.tags.map((tag) =>
      this.renderChip(tag, 'Remove tag', tag, () => this.removeTag(tag))
    );
  }

  renderSourceChips(kind) {
    return this.state[kind].map((id) =>
      this.renderChip(`${kind}:${id}`, 'Remove', this.sourceTitle(kind, id), () =>
        this.removeSource(kind, id)
      )
    );
  }

  renderCategorySelect() {
    const available = (this.props.categories || []).filter(
      (cat) => !this.state.categories.includes(cat.id)
    );
    return (
      <select
        className="posts-search__source-select"
        value=""
        disabled={!available.length}
        onChange={(ev) => this.addSource('categories', ev.target.value)}
      >
        <option value="">+ Category</option>
        {available.map((cat) => (
          <option key={cat.id} value={cat.id}>
            {cat.title}
          </option>
        ))}
      </select>
    );
  }

  renderFeedSelect() {
    const groups = feedGroups(this.props.feeds || [], this.state.feeds);
    return (
      <select
        className="posts-search__source-select"
        value=""
        disabled={!groups.length}
        onChange={(ev) => this.addSource('feeds', ev.target.value)}
      >
        <option value="">+ Feed</option>
        {groups.map(([category, feeds]) => (
          <optgroup key={category} label={category || 'No category'}>
            {feeds.map((feed) => (
              <option key={feed.id} value={feed.id}>
                {feed.title}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
    );
  }

  renderSources() {
    const st = this.state;
    const none = !st.categories.length && !st.feeds.length;
    return (
      <div className="posts-search__row">
        <label className="posts-search__label" title="Posts from any selected category or feed">
          Sources
        </label>
        <div className="posts-search__tags">
          {this.renderSourceChips('categories')}
          {this.renderSourceChips('feeds')}
          {none && <span className="posts-search__placeholder">All feeds</span>}
          {this.renderCategorySelect()}
          {this.renderFeedSelect()}
        </div>
      </div>
    );
  }

  renderStatus() {
    const st = this.state;
    if (!st.searched) {
      return 'Pick tags and/or sources, optionally a query, then Search.';
    }
    if (st.loading && !st.toRank) {
      return 'Finding posts…';
    }
    const parts = [];
    if (st.total > st.loaded) {
      parts.push(`newest ${st.loaded} of ${st.total} posts`);
    } else {
      parts.push(`${st.loaded} posts`);
    }
    if (this.activeQuery) {
      if (st.toRank && st.ranked < st.toRank) {
        parts.push(`ranking ${st.ranked}/${st.toRank}`);
      }
      parts.push(`${st.shown} at ≥ ${st.threshold}%`);
    }
    if (st.failed) {
      parts.push(`${st.failed} could not be ranked`);
    }
    return parts.join(' · ');
  }

  render() {
    const st = this.state;
    return (
      <form className="posts-search" onSubmit={(ev) => this.onSubmit(ev)}>
        <div className="posts-search__row">
          <label className="posts-search__label">Tags</label>
          <div className="posts-search__tags">
            {this.renderTags()}
            <input
              className="posts-search__tag-input"
              list="posts_search_tag_suggestions"
              value={st.tagInput}
              placeholder="Add tag, Enter"
              onChange={(ev) => this.onTagInput(ev.target.value)}
              onKeyDown={(ev) => this.onTagKeyDown(ev)}
            />
            <datalist id="posts_search_tag_suggestions">
              {st.suggestions.map((tag) => (
                <option key={tag} value={tag} />
              ))}
            </datalist>
          </div>
          <div className="posts-search__switch" role="group" aria-label="Tags match">
            {['and', 'or'].map((mode) => (
              <button
                type="button"
                key={mode}
                className={'posts-search__switch-btn' + (st.mode === mode ? ' is-active' : '')}
                onClick={() => this.setState({ mode })}
              >
                {mode.toUpperCase()}
              </button>
            ))}
          </div>
          <select
            className="posts-search__read"
            value={st.read}
            onChange={(ev) => this.setState({ read: ev.target.value })}
          >
            <option value="unread">Unread</option>
            <option value="read">Read</option>
            <option value="all">All</option>
          </select>
        </div>
        {this.renderSources()}
        <div className="posts-search__row posts-search__row--query">
          <label className="posts-search__label">Query</label>
          <input
            className="posts-search__query"
            value={st.query}
            maxLength={500}
            placeholder="What do you want to read about?"
            onChange={(ev) => this.setState({ query: ev.target.value })}
          />
          <div className="posts-search__range">
            {this.renderHistogram()}
            <input
              type="range"
              title="Minimum relevance"
              className="posts-search__slider"
              min="0"
              max="100"
              step="1"
              value={st.threshold}
              onChange={(ev) => this.onThreshold(ev.target.value)}
            />
          </div>
          <span className="posts-search__threshold">≥ {st.threshold}%</span>
          <button type="submit" className="posts-search__submit" disabled={st.loading}>
            {st.loading ? 'Searching…' : 'Search'}
          </button>
        </div>
        <div className="posts-search__status">
          {this.renderStatus()}
          {st.error && <span className="posts-search__error"> {st.error}</span>}
        </div>
        {st.loading && (
          <progress
            className="posts-search__progress"
            aria-label={st.toRank ? 'Ranking posts' : 'Finding posts'}
            max={st.toRank || 1}
            value={st.toRank ? st.ranked : undefined}
          />
        )}
      </form>
    );
  }
}
