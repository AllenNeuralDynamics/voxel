import assert from 'node:assert/strict';
import { test } from 'node:test';

import { Trace } from './signals.ts';

const coarse = { start: 0, step: 4, low: [0, 2], high: [3, 5] };
const fine = { start: 4, step: 1, low: [2, 5, 3, 4], high: [2, 5, 3, 4] };

test('the finest envelope that holds a sample answers', () => {
  const trace = new Trace([coarse, fine], 8);
  assert.equal(trace.sample(5), 5);
  assert.equal(trace.sample(1), null);
  assert.deepEqual(trace.between(0, 4), [0, 3]);
  assert.deepEqual(trace.between(4, 6), [2, 5]);
});

test('sample numbers past 1 cycle wrap around, and a range covers every envelope sent', () => {
  const trace = new Trace([coarse, fine], 8);
  assert.equal(trace.sample(13), 5);
  assert.deepEqual(trace.range, [0, 5]);
  assert.equal(new Trace([], 8).between(0, 8), null);
});
