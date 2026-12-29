import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { FeedReviewPage } from '../feed-review.js';

const data = {
  categories: [
    {
      id: 'c',
      title: 'News',
      feeds: [
        { id: 'a', title: 'Alpha', provider: 'telegram' },
        { id: 'b', title: 'Beta', provider: 'x' },
      ],
    },
  ],
  selected: [{ kind: 'category', id: 'c' }],
  limits: { default: 50, max: 300 },
};
let page;

beforeEach(() => {
  vi.useFakeTimers();
  document.body.innerHTML = '<div id="root"></div>';
  page = new FeedReviewPage(document.getElementById('root'), data);
  page.init();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const answer = (review) => ({ ok: true, json: async () => ({ data: review }) });

test('selecting feeds, submitting and polling to a result', async () => {
  page.root.querySelector('[data-action="select-feeds"]').click();
  expect(page.root.querySelector('[data-part="count"]').textContent).toBe('2 selected');
  page.root.querySelector('[data-action="kind"][data-kind="ask"]').click();
  const query = page.root.querySelector('textarea');
  query.value = 'Why?';
  query.dispatchEvent(new window.Event('change', { bubbles: true }));

  const review = { id: '1', kind: 'ask', params: { query: 'Why?', sources: [] }, steps: [] };
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(answer({ ...review, status: 'pending' }))
    .mockResolvedValueOnce(answer({ ...review, status: 'done', result: { answer: 'Because' } }));
  vi.stubGlobal('fetch', fetchMock);
  await page.submit();
  const sent = JSON.parse(fetchMock.mock.calls[0][1].body);
  expect(sent.kind).toBe('ask');
  expect(sent.params.query).toBe('Why?');
  expect(sent.params.sources.map((item) => item.id)).toEqual(['a', 'b']);

  await vi.advanceTimersByTimeAsync(2100);
  expect(page.root.querySelector('.freview-answer').textContent).toBe('Because');
  await vi.advanceTimersByTimeAsync(10000);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

test('select all follows the provider filter', () => {
  const count = () => page.root.querySelector('[data-part="count"]').textContent;
  const provider = page.root.querySelector('[data-part="provider"]');
  page.root.querySelector('[data-action="clear"]').click();
  provider.value = 'telegram';
  provider.dispatchEvent(new window.Event('change', { bubbles: true }));
  page.root.querySelector('[data-action="all-feeds"]').click();
  expect([...page.selected.values()]).toEqual([{ kind: 'feed', id: 'a' }]);
  page.root.querySelector('[data-action="all-categories"]').click();
  expect([...page.selected.values()]).toEqual([
    { kind: 'category', id: 'c', provider: 'telegram' },
  ]);
  provider.value = 'x';
  provider.dispatchEvent(new window.Event('change', { bubbles: true }));
  expect(count()).toBe('1 selected (1 not shown)');
});

test('a long selection arrives through session storage once', () => {
  window.sessionStorage.setItem('compare-feeds-selection', '[{"kind":"feed","id":"b"}]');
  const make = () => new FeedReviewPage(document.createElement('div'), { ...data, selected: [] });
  expect([...make().selected.keys()]).toEqual(['feed:b']);
  expect(make().selected.size).toBe(0);
});

test('a server error is shown next to the form', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ error: 'Select at least two' }),
    })
  );
  await page.submit();
  expect(page.root.querySelector('[data-part="error"]').textContent).toBe('Select at least two');
});
