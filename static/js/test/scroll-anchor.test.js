import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ScrollAnchor,
  anchorDelta,
  captureAnchor,
  firstVisible,
  viewportTop,
} from '../libs/scroll-anchor.js';

/* Posts stacked vertically: [{id, top, height}], tops relative to the viewport. */
function fakeList(specs) {
  const nodes = specs.map((spec) => ({
    dataset: { postId: spec.id },
    spec,
    getBoundingClientRect: () => ({ top: spec.top, bottom: spec.top + spec.height }),
  }));
  nodes.forEach((node, i) => {
    node.nextElementSibling = nodes[i + 1] || null;
  });
  return { nodes, querySelectorAll: () => nodes };
}

function fakeWindow(headerBottom = 0) {
  const listeners = new Map();
  const win = {
    scrolled: [],
    document: {
      getElementById: () =>
        headerBottom
          ? { getBoundingClientRect: () => ({ height: 46, bottom: headerBottom }) }
          : null,
    },
    scrollBy: (x, y) => win.scrolled.push(y),
    setTimeout: () => 1,
    clearTimeout: () => {},
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: (type) => listeners.delete(type),
    listeners,
  };
  return win;
}

test('viewportTop is the bottom of a visible header, else 0', () => {
  assert.equal(viewportTop(fakeWindow(46).document), 46);
  assert.equal(viewportTop(fakeWindow(0).document), 0);
});

test('firstVisible picks the first post reaching below the viewport top', () => {
  const list = fakeList([
    { id: '1', top: -500, height: 400 },
    { id: '2', top: -100, height: 300 },
    { id: '3', top: 200, height: 100 },
  ]);
  assert.equal(firstVisible(list, 0).dataset.postId, '2');
  assert.equal(firstVisible(list, 250).dataset.postId, '3');
});

test('captureAnchor clamps the offset so a hidden post header comes into view', () => {
  const list = fakeList([
    { id: '1', top: -300, height: 800 },
    { id: '2', top: 500, height: 100 },
  ]);
  assert.deepEqual(captureAnchor(list.nodes[0], -Infinity), { id: '1', next: '2', offset: -300 });
  assert.equal(captureAnchor(list.nodes[0], 46).offset, 46);
});

test('anchorDelta measures drift and falls back to the next post', () => {
  const list = fakeList([
    { id: '1', top: 0, height: 100 },
    { id: '2', top: 350, height: 100 },
  ]);
  assert.equal(anchorDelta(list, { id: '2', offset: 100 }), 250);
  assert.equal(anchorDelta(list, { id: 'gone', next: '1', offset: 0 }), 0);
  assert.equal(anchorDelta(list, { id: 'gone', next: 'gone2', offset: 0 }), null);
});

test('ScrollAnchor keeps the pinned post in place when content above grows', () => {
  const win = fakeWindow();
  const list = fakeList([
    { id: '1', top: -200, height: 100 },
    { id: '2', top: 50, height: 100 },
  ]);
  const anchor = new ScrollAnchor(win);
  anchor.setContainer(list);
  anchor.pin();
  assert.equal(anchor.anchor.id, '2');
  list.nodes[1].spec.top = 650; // post 1 expanded by 600px
  anchor.restore();
  assert.deepEqual(win.scrolled, [600]);
});

test('ScrollAnchor releases on reader input and when the post disappears', () => {
  const win = fakeWindow();
  const list = fakeList([{ id: '1', top: 10, height: 100 }]);
  const anchor = new ScrollAnchor(win);
  anchor.setContainer(list);
  anchor.pin();
  assert.ok(win.listeners.has('wheel'));
  win.listeners.get('wheel')();
  assert.equal(anchor.active, false);

  anchor.pin();
  list.nodes[0].dataset.postId = 'other';
  anchor.restore();
  assert.equal(anchor.active, false);
  assert.deepEqual(win.scrolled, []);
});
