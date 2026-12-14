import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

import { tagCloudScale, computeTagCloudPosition } from '../components/canvas-topic-tags-cloud.js';
import { FeedCanvas } from '../components/feed-canvas.js';

function mockFetch(payload) {
  const fetchMock = vi.fn(() =>
    Promise.resolve({
      ok: true,
      status: 200,
      json: () => Promise.resolve(payload),
    })
  );
  globalThis.fetch = fetchMock;
  return fetchMock;
}

describe('tagCloudScale', () => {
  it('mirrors topic title zoom scaling when zoomed out and grows when zoomed in', () => {
    expect(tagCloudScale(0.2)).toEqual({ cardScale: 1, fontScale: 1.2 });
    expect(tagCloudScale(1.0)).toEqual({ cardScale: 1, fontScale: 1.0 });
    expect(tagCloudScale(1.6)).toEqual({ cardScale: 1.5, fontScale: 1.6 });
    expect(tagCloudScale(2.5)).toEqual({ cardScale: 1.5, fontScale: 1.6 });
  });
});

describe('computeTagCloudPosition', () => {
  it('aligns to the left of the post column and top of the topic when space permits', () => {
    const pos = computeTagCloudPosition({
      layout: { top: 200, height: 80 },
      x: 340,
      y: 30,
      scale: 1,
      postsLeft: 0,
      cardWidth: 260,
      cardHeight: 140,
      viewportWidth: 1400,
      viewportHeight: 900,
    });
    expect(pos).toEqual({ left: 64, top: 230 });
  });

  it('clamps horizontally inside the viewport when the post sits near the left edge', () => {
    const pos = computeTagCloudPosition({
      layout: { top: 100, height: 60 },
      x: 40,
      y: 30,
      scale: 1,
      postsLeft: 0,
      cardWidth: 260,
      cardHeight: 140,
      viewportWidth: 1200,
      viewportHeight: 800,
    });
    expect(pos).toEqual({ left: 12, top: 130 });
  });

  it('sticks to the top edge while a tall topic scrolls above the viewport', () => {
    const pos = computeTagCloudPosition({
      layout: { top: 100, height: 900 },
      x: 340,
      y: -350,
      scale: 1,
      postsLeft: 0,
      cardWidth: 260,
      cardHeight: 140,
      viewportWidth: 1400,
      viewportHeight: 900,
    });
    expect(pos.top).toBe(12);

    // Once scrolled almost past the topic bottom, the cloud rides up with the bottom edge.
    const nearEnd = computeTagCloudPosition({
      layout: { top: 100, height: 900 },
      x: 340,
      y: -920,
      scale: 1,
      postsLeft: 0,
      cardWidth: 260,
      cardHeight: 140,
      viewportWidth: 1400,
      viewportHeight: 900,
    });
    expect(nearEnd.top).toBe(12);
  });

  it('clamps vertically to the bottom padding when a topic starts near the bottom edge', () => {
    const pos = computeTagCloudPosition({
      layout: { top: 820, height: 40 },
      x: 340,
      y: 30,
      scale: 1,
      postsLeft: 0,
      cardWidth: 260,
      cardHeight: 140,
      viewportWidth: 1400,
      viewportHeight: 900,
    });
    expect(pos.top).toBe(748);
  });
});

describe('FeedCanvas topic tags cloud integration', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <main id="feed_canvas">
        <div id="feed_canvas_viewport">
          <div id="feed_canvas_document">
            <section id="canvas_posts">
              <article class="canvas-post" data-post-id="p1">
                <div class="canvas-post__text">
                  <span class="canvas-sentence" data-sentence-number="1">Quantum hardware news.</span>
                  <span class="canvas-sentence" data-sentence-number="2">Qubit breakthroughs continue.</span>
                </div>
              </article>
            </section>
            <aside id="canvas_topic_rail"><div id="canvas_topic_cards"></div></aside>
          </div>
        </div>
      </main>
      <div id="canvas_levels"></div>`;

    const root = document.getElementById('feed_canvas');
    Object.defineProperty(root, 'clientWidth', { value: 1400, configurable: true });
    Object.defineProperty(root, 'clientHeight', { value: 900, configurable: true });
    root.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      right: 1400,
      bottom: 900,
      width: 1400,
      height: 900,
    });

    const doc = document.getElementById('feed_canvas_document');
    doc.getBoundingClientRect = () => ({
      left: 40,
      top: 30,
      right: 940,
      bottom: 530,
      width: 900,
      height: 500,
    });

    const posts = document.getElementById('canvas_posts');
    Object.defineProperty(posts, 'offsetLeft', { value: 300, configurable: true });
    Object.defineProperty(posts, 'offsetHeight', { value: 500, configurable: true });

    document.querySelectorAll('.canvas-sentence').forEach((el, idx) => {
      el.getBoundingClientRect = () => ({
        left: 340,
        top: 130 + idx * 40,
        right: 840,
        bottom: 165 + idx * 40,
        width: 500,
        height: 35,
      });
    });

    window.canvasPosts = [{ post_id: 'p1', read: false, groups: { 'Tech > Quantum': [1, 2] } }];
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    delete globalThis.fetch;
  });

  function createCanvas() {
    const canvas = new FeedCanvas();
    canvas.init();
    if (canvas.tagsCloud) {
      canvas.tagsCloud.fetchDelayMs = 0;
      canvas.tagsCloud.hideDelayMs = 150;
    }
    return canvas;
  }

  it('fetches TF-IDF cloud tags on card hover, renders weighted links, and caches repeat hovers', async () => {
    const fetchMock = mockFetch({
      data: {
        topic: 'Tech > Quantum',
        sentences_count: 2,
        tags: [
          {
            tag: 'quantum',
            url: '/tag-info/quantum',
            count: 2,
            posts_count: 1,
            tfidf: 3.5,
            weight: 1.0,
          },
          {
            tag: 'qubit',
            url: '/tag-info/qubit',
            count: 1,
            posts_count: 1,
            tfidf: 2.1,
            weight: 0.25,
          },
        ],
      },
    });
    const canvas = createCanvas();
    const card = [...document.querySelectorAll('.canvas-topic-card')].find(
      (item) => item.title === 'Tech > Quantum'
    );
    expect(card).toBeTruthy();

    const cloud = document.querySelector('.canvas-topic-tags-cloud');
    card.dispatchEvent(new window.MouseEvent('mouseover', { bubbles: true }));
    await vi.waitFor(() =>
      expect(cloud.querySelectorAll('.canvas-topic-tags-cloud__tag')).toHaveLength(2)
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/topic-tags');
    expect(JSON.parse(options.body)).toEqual({
      topic: 'Tech > Quantum',
      post_ids: ['p1'],
      mode: 'cloud',
      limit: 24,
      sentence_numbers: [1, 2],
    });

    expect(cloud.hidden).toBe(false);
    const links = [...cloud.querySelectorAll('.canvas-topic-tags-cloud__tag')];
    expect(links.map((link) => link.textContent)).toEqual(['quantum', 'qubit']);
    expect(links[0].getAttribute('href')).toBe('/tag-info/quantum');
    expect(links[0].dataset.weightTier).toBe('high');
    expect(links[1].dataset.weightTier).toBe('low');
    expect(links[0].style.getPropertyValue('--tag-weight')).toBe('1');

    // Moving away and hovering back reuses the cache without a second fetch.
    card.dispatchEvent(new window.MouseEvent('mouseout', { bubbles: true }));
    vi.advanceTimersByTime(200);
    expect(cloud.hidden).toBe(true);

    card.dispatchEvent(new window.MouseEvent('mouseover', { bubbles: true }));
    expect(cloud.hidden).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    // Keep reference to canvas to ensure no unused warning.
    expect(canvas.nodes.length).toBeGreaterThan(0);
  });

  it('stays open when moving the pointer onto the tags cloud and updates zoom/pan position', async () => {
    mockFetch({
      data: {
        topic: 'Tech > Quantum',
        sentences_count: 2,
        tags: [{ tag: 'quantum', url: '/tag-info/quantum', count: 2, weight: 1 }],
      },
    });
    const canvas = createCanvas();
    const card = [...document.querySelectorAll('.canvas-topic-card')].find(
      (item) => item.title === 'Tech > Quantum'
    );
    const cloud = document.querySelector('.canvas-topic-tags-cloud');

    card.dispatchEvent(new window.MouseEvent('mouseover', { bubbles: true }));
    await vi.waitFor(() =>
      expect(cloud.querySelectorAll('.canvas-topic-tags-cloud__tag')).toHaveLength(1)
    );

    card.dispatchEvent(new window.MouseEvent('mouseout', { bubbles: true }));
    cloud.dispatchEvent(new window.MouseEvent('mouseenter'));
    vi.advanceTimersByTime(300);
    expect(cloud.hidden).toBe(false);
    expect(canvas.hoverLayout).not.toBeNull();

    canvas.setView({ scale: 1.5, x: 100, y: -40 });
    expect(cloud.style.getPropertyValue('--tag-cloud-card-zoom')).toBe('1.5');
    expect(cloud.style.getPropertyValue('--tag-cloud-font-zoom')).toBe('1.5');

    cloud.dispatchEvent(new window.MouseEvent('mouseleave'));
    vi.advanceTimersByTime(200);
    expect(cloud.hidden).toBe(true);
    expect(canvas.hoverLayout).toBeNull();
  });

  it('hides the cloud on layoutTopics and clears cache on setPosts', async () => {
    const fetchMock = mockFetch({
      data: {
        topic: 'Tech > Quantum',
        sentences_count: 2,
        tags: [{ tag: 'quantum', url: '/tag-info/quantum', count: 2, weight: 1 }],
      },
    });
    const canvas = createCanvas();
    const card = [...document.querySelectorAll('.canvas-topic-card')].find(
      (item) => item.title === 'Tech > Quantum'
    );
    const cloud = document.querySelector('.canvas-topic-tags-cloud');

    card.dispatchEvent(new window.MouseEvent('mouseover', { bubbles: true }));
    await vi.waitFor(() =>
      expect(cloud.querySelectorAll('.canvas-topic-tags-cloud__tag')).toHaveLength(1)
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(cloud.hidden).toBe(false);

    canvas.layoutTopics();
    expect(cloud.hidden).toBe(true);

    canvas.setPosts(window.canvasPosts, false);
    expect(canvas.tagsCloud.cache.size).toBe(0);
  });
});
