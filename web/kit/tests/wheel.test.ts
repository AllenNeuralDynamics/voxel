import assert from 'node:assert/strict';
import { test } from 'node:test';

import { wheelStepper } from '../src/controls/numeric/wheel.ts';

const pixels = (deltaY: number, timeStamp: number) => ({ deltaY, deltaMode: 0, timeStamp });

test('the wheel responds immediately, accumulates small movements and resets after a pause', () => {
  const step = wheelStepper();
  assert.equal(step(pixels(-2, 0)), 1);
  assert.equal(step(pixels(-15, 10)), 0);
  assert.equal(step(pixels(-15, 20)), 1);
  assert.equal(step(pixels(-95, 30)), 3);
  assert.equal(step(pixels(3, 1000)), -1);
});

test('line and page deltas are scaled, and a stationary wheel does nothing', () => {
  const step = wheelStepper();
  assert.equal(step(pixels(0, 0)), 0);
  step(pixels(-1, 1000));
  assert.equal(step({ deltaY: -3, deltaMode: 1, timeStamp: 1016 }), 1);
  assert.ok(step({ deltaY: -1, deltaMode: 2, timeStamp: 1032 }) > 1);
});
