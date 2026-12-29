// HTML rendering for the feed review page. Pure functions: data in, markup out.
import { escapeHtml, formatDate } from './anthology-common.js';

export const KINDS = {
  compare: { label: 'Compare', methods: ['text', 'decisions', 'llm'] },
  ask: { label: 'Ask', methods: ['llm'] },
  rank: { label: 'Rank', methods: ['decisions', 'llm'] },
};

export const METHOD_LABELS = {
  text: 'Word overlap (fast, no AI)',
  decisions: 'Decisions API',
  llm: 'LLM',
};

// Matches MAX_MATRIX_SOURCES on the server, which lists only the closest pairs above it.
const MAX_MATRIX_SOURCES = 40;

function isLarge(result) {
  return result.sources.length > MAX_MATRIX_SOURCES;
}

const VERDICTS = {
  redundant: 'Covered by other sources, mainly',
  lead: 'Keep: the others repeat it',
  keep: 'Keep',
  unknown: 'Not enough shared dates to tell',
};

export function isRunning(review) {
  return ['pending', 'processing'].includes(review?.status) && !review.stuck;
}

export function percentText(value) {
  return value === null || value === undefined ? '–' : `${Math.round(value)}%`;
}

function numberText(value) {
  return value === null || value === undefined ? '–' : String(Math.round(value * 10) / 10);
}

function postLink(pid, text) {
  return `<a href="/post-grouped/${encodeURIComponent(pid)}" target="_blank" rel="noopener">${escapeHtml(text)}</a>`;
}

// ============================================================
// Source picker
// ============================================================

export function sourceKey(kind, id, provider) {
  return provider ? `${kind}:${id}@${provider}` : `${kind}:${id}`;
}

function averageQuality(feeds) {
  let posts = 0;
  let total = 0;
  for (const feed of feeds) {
    if (feed.posts_scored && feed.quality !== null && feed.quality !== undefined) {
      posts += feed.posts_scored;
      total += feed.quality * feed.posts_scored;
    }
  }
  return posts ? total / posts : null;
}

/**
 * Categories as one provider sees them. A category shared with other providers
 * is marked with the provider, so ticking it takes only that provider's feeds.
 */
export function categoriesOfProvider(categories, provider) {
  if (!provider) {
    return categories;
  }
  return categories
    .map((category) => {
      const feeds = category.feeds.filter((feed) => feed.provider === provider);
      return feeds.length === category.feeds.length
        ? category
        : { ...category, feeds, provider, quality: averageQuality(feeds) };
    })
    .filter((category) => category.feeds.length);
}

/** @returns {string[]} providers that have feeds, sorted */
export function listProviders(categories) {
  const found = categories.flatMap((category) => category.feeds.map((feed) => feed.provider));
  return [...new Set(found.filter(Boolean))].sort();
}

function sourceCheckbox(kind, item, selected) {
  // Only a category is narrowed by provider; a feed belongs to exactly one.
  const provider = kind === 'category' ? item.provider : '';
  const key = sourceKey(kind, item.id, provider);
  const quality =
    item.quality === null || item.quality === undefined
      ? ''
      : `<span class="freview-quality" title="Quality score">${escapeHtml(numberText(item.quality))}</span>`;
  return `<label class="freview-source">
    <input type="checkbox" data-kind="${kind}" data-id="${escapeHtml(item.id)}" ${provider ? `data-provider="${escapeHtml(provider)}"` : ''} ${selected.has(key) ? 'checked' : ''} ${item.id ? '' : 'disabled'} />
    <span class="freview-source__title">${escapeHtml(item.title)}</span>${quality}
  </label>`;
}

/** Categories with a hit in their title keep every feed; others keep matching feeds. */
export function filterCategories(categories, needle) {
  const text = needle.trim().toLowerCase();
  if (!text) {
    return categories;
  }
  return categories
    .map((category) =>
      category.title.toLowerCase().includes(text)
        ? category
        : {
            ...category,
            feeds: category.feeds.filter((feed) => feed.title.toLowerCase().includes(text)),
          }
    )
    .filter((category) => category.feeds.length);
}

export function renderPicker(categories, selected, opened) {
  if (!categories.length) {
    return '<p class="freview-muted">No feeds found.</p>';
  }
  return categories
    .map((category) => {
      const open =
        opened.has(category.id) ||
        category.feeds.some((feed) => selected.has(sourceKey('feed', feed.id)));
      return `<details class="freview-category" data-category="${escapeHtml(category.id)}" ${open ? 'open' : ''}>
        <summary>${sourceCheckbox('category', category, selected)}
          <span class="freview-muted">${category.feeds.length}</span></summary>
        <button type="button" class="freview-link" data-action="select-feeds" data-category="${escapeHtml(category.id)}">Select each feed separately</button>
        ${category.feeds.map((feed) => sourceCheckbox('feed', feed, selected)).join('')}
      </details>`;
    })
    .join('');
}

// ============================================================
// Results
// ============================================================

function heatCell(value, attrs = '') {
  const alpha = value === null || value === undefined ? 0 : Math.min(100, value) / 125;
  return `<td class="freview-heat" style="--heat:${alpha.toFixed(2)}" ${attrs}>`;
}

function judgingNote(judging, method) {
  if (!judging) {
    return '';
  }
  const unjudged = judging.failed + judging.skipped;
  const name = METHOD_LABELS[method] || method;
  const warning = unjudged
    ? ` Not judged: ${unjudged} (${judging.failed} failed, ${judging.skipped} over the limit). Those use word overlap instead.`
    : '';
  return `<p class="${judging.failed ? 'freview-warning' : 'freview-muted'}">${escapeHtml(name)} checked ${judging.judged} uncertain post pairs.${warning}</p>`;
}

const VERDICT_ORDER = ['redundant', 'lead', 'keep', 'unknown'];

/** Long lists start with the sources to act on; short ones keep the picked order. */
function orderedSources(result) {
  if (!isLarge(result)) {
    return result.sources;
  }
  return [...result.sources].sort(
    (a, b) =>
      VERDICT_ORDER.indexOf(a.verdict) - VERDICT_ORDER.indexOf(b.verdict) ||
      (b.repeated_percent ?? -1) - (a.repeated_percent ?? -1)
  );
}

function compareSources(result, titles) {
  const rows = orderedSources(result)
    .map((source) => {
      const verdict =
        source.verdict === 'redundant'
          ? `<strong>${VERDICTS.redundant} ${escapeHtml(titles[source.repeated_by])}</strong>`
          : VERDICTS[source.verdict];
      return `<tr>
        <td>${escapeHtml(source.title)}</td>
        <td>${percentText(source.repeated_percent)} <span class="freview-muted">${source.repeated} of ${source.comparable}</span></td>
        <td>${verdict}</td>
        <td>${numberText(source.quality)}</td>
        <td>${numberText(source.per_day)}</td>
        <td>${source.posts} <span class="freview-muted">${escapeHtml(formatDate(source.from))} – ${escapeHtml(formatDate(source.to))}</span></td>
      </tr>`;
    })
    .join('');
  return `<div class="freview-scroll freview-scroll--tall"><table class="freview-table">
    <thead><tr><th>Source</th><th>Repeated elsewhere</th><th>Verdict</th><th>Quality</th><th>Posts per day</th><th>Posts compared</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

/** Percentages for one matrix direction: how much of `row` is found in `column`. */
export function pairCell(pairs, row, column) {
  for (const [index, pair] of pairs.entries()) {
    if (pair.a === row && pair.b === column) {
      return { index, overlap: pair.a_in_b, topics: pair.topics };
    }
    if (pair.b === row && pair.a === column) {
      return { index, overlap: pair.b_in_a, topics: pair.topics };
    }
  }
  return null;
}

function compareMatrix(result, metric) {
  const head = result.sources
    .map((source) => `<th scope="col">${escapeHtml(source.title)}</th>`)
    .join('');
  const body = result.sources
    .map((row) => {
      const cells = result.sources
        .map((column) => {
          const cell = row.key === column.key ? null : pairCell(result.pairs, row.key, column.key);
          if (!cell) {
            return '<td class="freview-heat freview-heat--empty"></td>';
          }
          return `${heatCell(cell[metric])}<button type="button" data-action="pair" data-pair="${cell.index}">${percentText(cell[metric])}</button></td>`;
        })
        .join('');
      return `<tr><th scope="row">${escapeHtml(row.title)}</th>${cells}</tr>`;
    })
    .join('');
  return `<div class="freview-scroll"><table class="freview-table freview-matrix"><thead><tr><th></th>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

/** Too many sources for a matrix: the closest pairs as a list. */
function comparePairs(result, titles) {
  if (!result.pairs.length) {
    return '<p>No two sources published the same posts.</p>';
  }
  const rows = result.pairs
    .map(
      (pair, index) => `<tr>
        <td>${escapeHtml(titles[pair.a])}</td><td>${escapeHtml(titles[pair.b])}</td>
        ${heatCell(pair.similarity)}<button type="button" data-action="pair" data-pair="${index}">${percentText(pair.similarity)}</button></td>
        <td>${percentText(pair.a_in_b)}</td><td>${percentText(pair.b_in_a)}</td><td>${percentText(pair.topics)}</td></tr>`
    )
    .join('');
  return `<h3>Sources that repeat each other most</h3>
    <p class="freview-muted">${result.pairs.length} of ${result.pairs_total} pairs. Select a percentage for details.</p>
    <div class="freview-scroll freview-scroll--tall"><table class="freview-table">
    <thead><tr><th>A</th><th>B</th><th>Same posts</th><th>A found in B</th><th>B found in A</th><th>Same topics</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

function pairDetails(result, index, titles) {
  const pair = result.pairs[index];
  if (!pair) {
    return '';
  }
  const a = escapeHtml(titles[pair.a]);
  const b = escapeHtml(titles[pair.b]);
  const examples = pair.examples
    .map(
      (item) =>
        `<li>${postLink(item.a.pid, item.a.title)}<br />${postLink(item.b.pid, item.b.title)}</li>`
    )
    .join('');
  return `<section class="freview-pair">
    <h3>${a} and ${b}: ${percentText(pair.similarity)} the same posts</h3>
    <p>${percentText(pair.a_in_b)} of ${a} is in ${b}. ${percentText(pair.b_in_a)} of ${b} is in ${a}. Topics are ${percentText(pair.topics)} alike.</p>
    ${examples ? `<p class="freview-muted">Closest repeated posts</p><ol>${examples}</ol>` : '<p class="freview-muted">No repeated posts found.</p>'}
  </section>`;
}

function renderMatrix(result, ui) {
  const metric = ui.metric === 'topics' ? 'topics' : 'overlap';
  const button = (name, label) =>
    `<button type="button" class="freview-tab" data-action="metric" data-metric="${name}" aria-pressed="${metric === name}">${label}</button>`;
  return `<div class="freview-tabs">${button('overlap', 'Same posts')}${button('topics', 'Same topics')}</div>
    <p class="freview-muted">${
      metric === 'overlap'
        ? 'How much of the row’s posts the column also published, counting only dates both cover.'
        : 'How alike the subjects are, even when the posts differ.'
    } Select a cell for details.</p>
    ${compareMatrix(result, metric)}`;
}

function renderCompare(review, ui) {
  const result = review.result;
  const titles = Object.fromEntries(result.sources.map((source) => [source.key, source.title]));
  const covered = result.sources.filter((source) => source.verdict === 'redundant').length;
  return `<p>${covered} of ${result.sources.length} sources are mostly covered by the others.</p>
    ${judgingNote(result.judging, review.params.method)}
    ${compareSources(result, titles)}
    ${isLarge(result) ? comparePairs(result, titles) : renderMatrix(result, ui)}
    ${pairDetails(result, ui.pair, titles)}`;
}

function renderRank(review) {
  const { sources, posts, metrics } = review.result;
  const failed = metrics.failed
    ? `<p class="freview-warning">${metrics.failed} of ${metrics.posts} posts could not be scored and are left out.</p>`
    : '';
  const sourceRows = sources
    .map(
      (source) => `<tr><td>${escapeHtml(source.title)}</td>
        ${heatCell(source.score)}${numberText(source.score)}</td>
        <td>${source.hits} of ${source.scored} (${percentText(source.hits_percent)})</td>
        <td>${numberText(source.quality)}</td></tr>`
    )
    .join('');
  const postRows = posts
    .map(
      (post) => `<tr>${heatCell(post.score)}${numberText(post.score)}</td>
        <td>${postLink(post.pid, post.title)}</td><td>${escapeHtml(post.feed_title)}</td>
        <td>${escapeHtml(formatDate(post.date))}</td></tr>`
    )
    .join('');
  return `${failed}
    <div class="freview-scroll"><table class="freview-table"><thead><tr><th>Source</th><th>Average score</th><th>Good matches (60+)</th><th>Quality</th></tr></thead><tbody>${sourceRows}</tbody></table></div>
    <h3>Best posts</h3>
    <div class="freview-scroll"><table class="freview-table"><thead><tr><th>Score</th><th>Post</th><th>Feed</th><th>Date</th></tr></thead><tbody>${postRows}</tbody></table></div>`;
}

function inlineMarkup(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\[post:\s*([^\]]+)\]/g, (_match, ids) =>
      ids
        .split(',')
        .map((id) => id.replace(/^\s*(?:post:)?\s*/, '').trim())
        .filter(Boolean)
        .map((id) => {
          // The text is already escaped; undo that for the URL only.
          const raw = id
            .replace(/&lt;/g, '<')
            .replace(/&gt;/g, '>')
            .replace(/&quot;/g, '"')
            .replace(/&#39;/g, "'")
            .replace(/&amp;/g, '&');
          return `<a class="freview-cite" href="/post-grouped/${encodeURIComponent(raw)}" target="_blank" rel="noopener">post</a>`;
        })
        .join(' ')
    );
}

/** The small Markdown subset models use in answers; everything else stays text. */
export function renderAnswer(text) {
  const html = [];
  let list = null;
  const closeList = () => {
    if (list) {
      html.push(`</${list}>`);
      list = null;
    }
  };
  for (const line of String(text || '').split('\n')) {
    const heading = line.match(/^#{1,6}\s+(.*)/);
    const bullet = line.match(/^\s*[-*•]\s+(.*)/);
    const numbered = line.match(/^\s*(\d+)[.)]\s+(.*)/);
    if (bullet || numbered) {
      const tag = bullet ? 'ul' : 'ol';
      if (list !== tag) {
        closeList();
        html.push(numbered ? `<ol start="${numbered[1]}">` : '<ul>');
        list = tag;
      }
      html.push(`<li>${inlineMarkup(bullet ? bullet[1] : numbered[2])}</li>`);
    } else if (heading) {
      closeList();
      html.push(`<h3>${inlineMarkup(heading[1])}</h3>`);
    } else if (line.trim()) {
      closeList();
      html.push(`<p>${inlineMarkup(line)}</p>`);
    }
  }
  closeList();
  return html.join('');
}

function renderSteps(steps, open) {
  if (!steps?.length) {
    return '';
  }
  const rows = steps
    .map(
      (step) =>
        `<li class="${step.subagent ? 'freview-step--sub' : ''}"><code>${escapeHtml(step.tool)}</code> <span class="freview-muted">${escapeHtml(step.args)}</span></li>`
    )
    .join('');
  return `<details class="freview-steps" ${open ? 'open' : ''}><summary>${steps.length} tool calls</summary><ol>${rows}</ol></details>`;
}

function statusText(review) {
  if (review.stuck) {
    return 'The worker stopped responding. Run it again.';
  }
  if (review.status === 'pending') {
    return 'Waiting for a worker…';
  }
  const { done = 0, total = 0 } = review.progress || {};
  return total ? `Working… ${done} of ${total}` : 'Working…';
}

export function renderReview(review, ui = {}) {
  if (!review) {
    return '';
  }
  const running = isRunning(review);
  const title = review.params.query || `Comparing ${review.params.sources.length} sources`;
  let body;
  if (review.status === 'done') {
    const renderers = { compare: renderCompare, rank: renderRank };
    body = renderers[review.kind]
      ? renderers[review.kind](review, ui)
      : `<div class="freview-answer">${renderAnswer(review.result.answer)}</div>`;
  } else if (review.status === 'failed') {
    body = `<p class="freview-warning" role="alert">${escapeHtml(review.error || 'The review failed')}</p>`;
  } else {
    body = `<p role="status">${escapeHtml(statusText(review))}</p>`;
  }
  return `<section class="freview-result">
    <header><h2>${escapeHtml(title)}</h2>
      ${running ? '' : '<button type="button" class="freview-btn freview-btn--ghost" data-action="retry">Run again</button>'}
    </header>
    ${body}
    ${review.kind === 'ask' ? renderSteps(review.steps, running) : ''}
  </section>`;
}

export function renderHistory(reviews) {
  if (!reviews.length) {
    return '';
  }
  const rows = reviews
    .map(
      (review) => `<tr data-id="${escapeHtml(review.id)}">
        <td>${escapeHtml(KINDS[review.kind]?.label || review.kind)}</td>
        <td><a href="/compare-feeds/${encodeURIComponent(review.id)}">${escapeHtml(review.params.query || `${review.params.sources.length} sources`)}</a></td>
        <td>${escapeHtml(review.status)}</td>
        <td>${escapeHtml(formatDate(review.created_at))}</td>
        <td><button type="button" class="freview-link" data-action="delete">Delete</button></td></tr>`
    )
    .join('');
  return `<section><h2>History</h2><div class="freview-scroll"><table class="freview-table freview-history"><tbody>${rows}</tbody></table></div></section>`;
}
