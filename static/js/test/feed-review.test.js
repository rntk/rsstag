import test from 'node:test';
import assert from 'node:assert/strict';
import {
  filterCategories,
  isRunning,
  pairCell,
  renderAnswer,
  renderPicker,
  renderReview,
} from '../libs/feed-review-view.js';

const categories = [
  {
    id: 'c',
    title: 'News',
    feeds: [
      { id: 'a', title: 'Alpha' },
      { id: 'b', title: '<b>Beta' },
    ],
  },
  { id: 'd', title: 'Tech', feeds: [{ id: 'x', title: 'Xray' }] },
];

test('filterCategories matches feeds and whole categories', () => {
  assert.deepEqual(
    filterCategories(categories, 'alph').map((c) => c.feeds.map((f) => f.id)),
    [['a']]
  );
  assert.equal(filterCategories(categories, 'news')[0].feeds.length, 2);
  assert.equal(filterCategories(categories, ' ').length, 2);
});

test('renderPicker escapes titles and opens categories holding a selected feed', () => {
  const html = renderPicker(categories, new Map([['feed:b', {}]]), new Set());
  assert.ok(!html.includes('<b>Beta'));
  assert.match(html, /data-category="c" open/);
  assert.match(html, /data-id="b" checked/);
});

test('pairCell reads a pair from either side', () => {
  const pairs = [{ a: 'a', b: 'b', a_in_b: 90, b_in_a: 10, topics: 50 }];
  assert.deepEqual(pairCell(pairs, 'a', 'b'), { index: 0, overlap: 90, topics: 50 });
  assert.equal(pairCell(pairs, 'b', 'a').overlap, 10);
  assert.equal(pairCell(pairs, 'a', 'z'), null);
});

test('renderAnswer renders lists and citations and escapes everything else', () => {
  const html = renderAnswer(
    '## Top\n- **Alpha** [post:a/1]\n- Beta [post:2, 3]\n\n<img src=x onerror=1> [post:"><i>]'
  );
  assert.match(html, /<h3>Top<\/h3><ul><li><strong>Alpha<\/strong>/);
  assert.match(html, /href="\/post-grouped\/a%2F1"/);
  assert.match(html, /post-grouped\/2".*post-grouped\/3"/);
  assert.ok(!html.includes('<img') && !html.includes('<i>'));
});

test('renderReview shows judging failures, errors and running state', () => {
  const base = { kind: 'compare', params: { sources: [1, 2], method: 'decisions' } };
  const html = renderReview({
    ...base,
    status: 'done',
    result: {
      sources: [
        { key: 'a', title: 'A', verdict: 'redundant', repeated_by: 'b', repeated_percent: 80 },
        { key: 'b', title: 'B', verdict: 'keep', repeated_percent: null },
      ],
      pairs: [{ a: 'a', b: 'b', a_in_b: 80, b_in_a: null, topics: 40, examples: [] }],
      judging: { judged: 0, failed: 3, skipped: 0 },
    },
  });
  assert.match(html, /Not judged: 3/);
  assert.match(html, /Covered by other sources, mainly B/);
  assert.match(renderReview({ ...base, status: 'failed', error: '<x>' }), /&lt;x&gt;/);
  assert.match(
    renderReview({ ...base, status: 'processing', progress: { done: 1, total: 4 } }),
    /1 of 4/
  );
  assert.equal(isRunning({ status: 'processing', stuck: true }), false);
});
