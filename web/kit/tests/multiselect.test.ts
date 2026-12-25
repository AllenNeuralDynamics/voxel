import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  act,
  clickAction,
  keyAction,
  none,
  only,
  ordered,
  pickState,
  type ClickMode
} from '../src/layout/multiselect/multiselect.ts';

const items = ['a', 'b', 'c', 'd', 'e'];
const modifiers = { shiftKey: false, metaKey: false, ctrlKey: false, altKey: false };
const click = { ...modifiers, detail: 1 };

function press(key: string, extra: Partial<typeof modifiers> = {}, mode: ClickMode = 'select', mac = true) {
  return keyAction({ ...modifiers, key, ...extra }, mac, mode);
}

test('adding and removing items respects the platform modifier and list order', () => {
  const add = clickAction({ ...click, metaKey: true }, true);
  const remove = clickAction({ ...click, ctrlKey: true }, false);
  const selected = act(only('d'), add, items, 'b');
  assert.deepEqual(ordered(items, selected.picked), ['b', 'd']);
  assert.equal(selected.anchor, 'b');
  assert.deepEqual(act(selected, remove, items, 'd').picked, new Set(['b']));
  assert.equal(clickAction({ ...click, ctrlKey: true }, true), 'only');
});

test('moving focus preserves the range anchor in either direction', () => {
  const start = only('c');
  const moved = act(start, press('ArrowDown')!, items, 'c');
  assert.equal(moved.focus, 'd');
  assert.deepEqual(moved.picked, start.picked);
  const down = act(moved, press(' ', { shiftKey: true })!, items, 'e');
  assert.deepEqual(down.picked, new Set(['c', 'd', 'e']));
  const up = act(down, clickAction({ ...click, shiftKey: true }, true), items, 'a');
  assert.deepEqual(up, { picked: new Set(['a', 'b', 'c']), focus: 'a', anchor: 'c' });
  assert.equal(act(up, press('ArrowUp')!, items, 'a').focus, 'a');
  assert.deepEqual(act(up, press('Enter')!, items, 'b'), only('b'));
});

test('toggle mode applies the target state across a range and keeps unrelated picks', () => {
  const start = act(only('e'), clickAction(click, true, 'toggle'), items, 'a');
  const add = clickAction({ ...click, shiftKey: true }, true, 'toggle');
  const on = act(start, add, items, 'c');
  assert.deepEqual(on.picked, new Set(['a', 'b', 'c', 'e']));
  assert.equal(on.anchor, 'c');
  const off = act(on, press(' ', { shiftKey: true }, 'toggle')!, items, 'b');
  assert.deepEqual(off.picked, new Set(['a', 'e']));
});

test('a removed anchor falls back to a single selection or toggle', () => {
  const stale = { ...only('a'), anchor: 'removed' };
  assert.deepEqual(act(stale, 'range', items, 'c'), only('c'));
  assert.deepEqual(act(stale, 'span', items, 'c').picked, new Set(['a', 'c']));
});

test('double-click isolates one item and Enter on that item restores all in toggle mode', () => {
  const isolate = clickAction({ ...click, detail: 2 }, true, 'toggle');
  const selected = act(only('a'), isolate, items, 'c');
  assert.deepEqual(selected, only('c'));
  const restored = act(selected, press('Enter', {}, 'toggle')!, items, 'c');
  assert.deepEqual(restored.picked, new Set(items));
  assert.deepEqual(none(restored), { ...selected, picked: new Set() });
});

test('select all respects platform shortcuts and leaves unrelated keys alone', () => {
  assert.deepEqual(act(only('a'), press('a', { metaKey: true })!, items, 'a').picked, new Set(items));
  assert.equal(press('A', { ctrlKey: true }, 'select', false), 'all');
  assert.equal(press(' '), 'toggle');
  assert.equal(press('Tab'), null);
  assert.equal(press('a', { ctrlKey: true }), null);
  assert.equal(press('a', { metaKey: true, shiftKey: true }), null);
  assert.equal(press('ArrowDown', { shiftKey: true }), null);
  assert.equal(press('Enter', { altKey: true }), null);
});

test('only visible items contribute to the selection state', () => {
  const picked = new Set(['a', 'removed']);
  assert.deepEqual(ordered(items, picked), ['a']);
  assert.equal(pickState(items, picked), 'some');
  assert.equal(pickState(['a'], picked), 'all');
  assert.equal(pickState(['b'], picked), 'none');
  assert.equal(pickState([], picked), 'none');
});
