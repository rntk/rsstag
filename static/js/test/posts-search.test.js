import test from 'node:test';
import assert from 'node:assert/strict';

import {
  chunk,
  feedGroups,
  missingPids,
  normalizeQuery,
  pageWindow,
  scoreHistogram,
  visibleItems,
} from '../libs/posts-search.js';
import PostsSearchStorage from '../storages/posts-search-storage.js';
import { createEventSystem, createPost } from './helpers.js';

const items = () => [{ pos: 'a' }, { pos: 'b' }, { pos: 'c' }];

test('filter highlights persist through updates and clear on a search without tags', (t) => {
  const originalWindow = globalThis.window;
  globalThis.window = { rss_settings: { posts_on_page: 1 }, scrollTo() {} };
  t.after(() => {
    globalThis.window = originalWindow;
  });
  const storage = new PostsSearchStorage(createEventSystem());
  const posts = [createPost(1), createPost(2)];
  storage.showPosts(posts, true, ['apple', 'apples']);
  storage.showPosts(posts, false);
  storage.loadMorePosts();
  assert.deepEqual([...storage.getState().posts.keys()], ['2']);
  assert.deepEqual(storage.getState().filterWords, ['apple', 'apples']);

  storage.showPosts(posts, true, []);
  assert.deepEqual(storage.getState().filterWords, []);
});

test('normalizeQuery collapses whitespace', () => {
  assert.equal(normalizeQuery('  apple   pie \n'), 'apple pie');
  assert.equal(normalizeQuery(undefined), '');
});

test('chunk splits into fixed-size batches', () => {
  assert.deepEqual(chunk([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
  assert.deepEqual(chunk([], 2), []);
});

test('missingPids skips cached and failed posts', () => {
  const scores = new Map([['a', 90]]);
  assert.deepEqual(missingPids(items(), scores, new Set(['b'])), ['c']);
});

test('visibleItems filters by threshold and sorts by score', () => {
  const scores = new Map([
    ['a', 40],
    ['b', 95],
    ['c', 70],
  ]);
  const shown = visibleItems(items(), scores, 70, true);
  assert.deepEqual(
    shown.map((i) => [i.pos, i.relevance]),
    [
      ['b', 95],
      ['c', 70],
    ]
  );
});

test('visibleItems hides unranked posts and keeps all posts without a query', () => {
  const list = items();
  assert.equal(visibleItems(list, new Map(), 0, true).length, 0);
  list[0].relevance = 50;
  const all = visibleItems(list, new Map(), 70, false);
  assert.equal(all.length, 3);
  assert.equal(all[0].relevance, undefined);
});

test('pageWindow skips handled posts so the next ones move into the page', () => {
  const list = [{ pos: 1 }, { pos: 2 }, { pos: 3 }, { pos: 4 }, { pos: 5 }];
  const first = pageWindow(list, new Set(), 1, 2);
  assert.deepEqual(
    first.items.map((i) => i.pos),
    [1, 2]
  );
  assert.equal(first.hasMore, true);
  const after = pageWindow(list, new Set(['1', '2']), 1, 2);
  assert.deepEqual(
    after.items.map((i) => i.pos),
    [3, 4]
  );
  assert.equal(after.remaining, 3);
});

test('pageWindow clamps the page when posts run out', () => {
  const list = [{ pos: 1 }, { pos: 2 }, { pos: 3 }];
  const view = pageWindow(list, new Set(['3']), 2, 2);
  assert.equal(view.page, 1);
  assert.equal(view.hasMore, false);
  assert.deepEqual(
    view.items.map((i) => i.pos),
    [1, 2]
  );
});

test('feedGroups groups unselected feeds by category', () => {
  const feeds = [
    { id: 'a', title: 'A', category: 'News' },
    { id: 'b', title: 'B', category: 'Blogs' },
    { id: 'c', title: 'C', category: 'News' },
    { id: 'd', title: 'D' },
  ];
  assert.deepEqual(
    feedGroups(feeds, ['c']).map(([cat, list]) => [cat, list.map((f) => f.id)]),
    [
      ['News', ['a']],
      ['Blogs', ['b']],
      ['', ['d']],
    ]
  );
});

test('scoreHistogram buckets ranked posts and skips unranked ones', () => {
  const list = [{ pos: 'a' }, { pos: 'b' }, { pos: 'c' }, { pos: 'd' }, { pos: 'e' }];
  const scores = new Map([
    ['a', 0],
    ['b', 9.9],
    ['c', 70],
    ['d', 100],
  ]);
  assert.deepEqual(scoreHistogram(list, scores), [2, 0, 0, 0, 0, 0, 0, 1, 0, 1]);
  assert.deepEqual(scoreHistogram(list, scores, 2), [2, 2]);
});
