import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setImmediate } from 'node:timers/promises';

import { watchDevice } from '../src/gpu/device.ts';

function resource() {
  const { promise, resolve } = Promise.withResolvers<void>();
  return {
    lost: promise,
    lose: resolve,
    disposals: 0,
    dispose() {
      this.disposals++;
    }
  };
}

test('device loss recovers once and a second loss leaves outlines available', async () => {
  const first = resource();
  const second = resource();
  const available = [first, second];
  const updates: unknown[] = [];
  const stop = watchDevice(
    async () => available.shift()!,
    (value, message) => updates.push(value ?? message)
  );
  await setImmediate();
  first.lose();
  await setImmediate();
  assert.deepEqual(updates, [first, 'disconnected', second]);
  assert.equal(first.disposals, 1);
  second.lose();
  await setImmediate();
  assert.deepEqual(updates, [first, 'disconnected', second, 'disconnected']);
  stop();
  assert.equal(second.disposals, 1);
});

test('unmount releases a pending device without drawing or reconnecting', async () => {
  const pending = resource();
  const stop = watchDevice(
    async () => pending,
    () => assert.fail('unmounted canvas received an update')
  );
  stop();
  await setImmediate();
  assert.equal(pending.disposals, 1);
  pending.lose();
  await setImmediate();
});

test('unmount during recovery disposes the old and replacement devices exactly once', async () => {
  const first = resource();
  const next = resource();
  const recovery = Promise.withResolvers<typeof next>();
  const available = [Promise.resolve(first), recovery.promise];
  const updates: unknown[] = [];
  const stop = watchDevice(
    () => available.shift()!,
    (value) => updates.push(value)
  );
  await setImmediate();
  first.lose();
  await setImmediate();
  stop();
  recovery.resolve(next);
  await setImmediate();
  assert.deepEqual(updates, [first, undefined]);
  assert.equal(first.disposals, 1);
  assert.equal(next.disposals, 1);
});
