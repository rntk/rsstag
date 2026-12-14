import test from 'node:test';
import assert from 'node:assert/strict';

const { chunk } = await import('../components/canvas-topics.js');

test('chunk splits ids into requests of at most the given size', () => {
  const ids = Array.from({ length: 250 }, (_, index) => String(index));
  const parts = chunk(ids, 100);
  assert.deepEqual(
    parts.map((part) => part.length),
    [100, 100, 50]
  );
  assert.deepEqual(parts.flat(), ids);
});

test('chunk returns no requests for no ids', () => {
  assert.deepEqual(chunk([], 100), []);
});
