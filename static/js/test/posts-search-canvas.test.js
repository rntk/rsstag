import test from 'node:test';
import assert from 'node:assert/strict';

import {
  canvasPage,
  mergeUpdatedPosts,
  pidsWithStatus,
  samePids,
  topicsSummary,
} from '../libs/posts-search-canvas.js';

const items = [1, 2, 3, 4, 5].map((pos) => ({ pos }));

test('canvasPage slices one page and clamps the page number', () => {
  assert.deepEqual(canvasPage(items, 1, 2), { items: items.slice(0, 2), page: 1, pages: 3 });
  assert.deepEqual(canvasPage(items, 9, 2).page, 3);
  assert.deepEqual(canvasPage(items, 0, 2).page, 1);
  assert.deepEqual(canvasPage([], 1, 2), { items: [], page: 1, pages: 1 });
  assert.equal(canvasPage(items, 1, undefined).items.length, 1);
});

test('samePids compares order and length', () => {
  assert.equal(samePids(['1', '2'], ['1', '2']), true);
  assert.equal(samePids(['2', '1'], ['1', '2']), false);
  assert.equal(samePids([], ['1']), false);
});

const posts = [
  { post_id: 1, topics_status: 'ready' },
  { post_id: 2, topics_status: 'missing' },
  { post_id: 3, topics_status: 'pending' },
  { post_id: 4, topics_status: 'failed' },
  { post_id: 5, topics_status: 'missing' },
];

test('pidsWithStatus returns string ids', () => {
  assert.deepEqual(pidsWithStatus(posts, 'missing'), ['2', '5']);
});

test('topicsSummary counts ready, generating and failed posts', () => {
  assert.equal(topicsSummary(posts), 'topics for 1/5 posts · 1 generating · 1 failed');
  assert.equal(topicsSummary(posts.slice(0, 1)), 'topics for 1/1 posts');
  assert.equal(topicsSummary([]), '');
});

test('mergeUpdatedPosts replaces changed posts and keeps reader state', () => {
  const current = [
    { post_id: 1, topics_status: 'pending', read: true, relevance: 80 },
    { post_id: 2, topics_status: 'pending', read: false },
  ];
  const merged = mergeUpdatedPosts(current, [
    { post_id: 1, topics_status: 'ready', read: false, groups: { a: [1] } },
    { post_id: 2, topics_status: 'pending' },
  ]);
  assert.deepEqual(merged[0], {
    post_id: 1,
    topics_status: 'ready',
    read: true,
    relevance: 80,
    groups: { a: [1] },
  });
  assert.equal(merged[1], current[1]);
  assert.equal(mergeUpdatedPosts(current, [{ post_id: 2, topics_status: 'pending' }]), null);
});
