import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { FeedReviewPage } from '../feed-review.js';

const data = {
  categories: [
    {
      id: 'c',
      title: 'News',
      feeds: [
        { id: 'a', title: 'Alpha' },
        { id: 'b', title: 'Beta' },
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
