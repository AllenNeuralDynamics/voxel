import assert from 'node:assert/strict';
import { test } from 'node:test';

import { chipKey, fitFilters } from '../src/lib/ui/filters/filters.ts';

const fields = ['status', 'started', 'instrument'];
const empty = { value: '', selectionStart: 0, selectionEnd: 0 };
const backspace = { key: 'Backspace', repeat: false };

test('Backspace needs two distinct presses to remove one field', () => {
  const held = { ...backspace, repeat: true };
  assert.equal(chipKey([], undefined, empty, backspace), undefined);
  assert.equal(chipKey(fields, undefined, empty, held), undefined);
  const selected = chipKey(fields, undefined, empty, backspace);
  assert.deepEqual(selected, { focus: 'instrument' });
  assert.deepEqual(chipKey(fields, selected.focus, empty, held), selected);
  assert.deepEqual(chipKey(fields, selected.focus, empty, backspace), { remove: 'instrument' });
});

test('only a collapsed caret at the start can move left from text into filters', () => {
  const left = { key: 'ArrowLeft', repeat: false };
  const input = { ...empty, value: 'scan' };
  assert.equal(chipKey(fields, undefined, input, backspace), undefined);
  assert.equal(chipKey(fields, undefined, { ...input, selectionEnd: 4 }, left), undefined);
  assert.equal(chipKey(fields, undefined, { ...input, selectionStart: 1, selectionEnd: 1 }, left), undefined);
  assert.deepEqual(chipKey(fields, undefined, input, left), { focus: 'instrument' });
});

test('chip navigation stops at the first filter and returns to text past the last', () => {
  const press = (field: string, key: string) => chipKey(fields, field, empty, { key, repeat: false });
  assert.deepEqual(press('status', 'ArrowLeft'), { focus: 'status' });
  assert.deepEqual(press('instrument', 'ArrowLeft'), { focus: 'started' });
  assert.deepEqual(press('status', 'ArrowRight'), { focus: 'started' });
  assert.deepEqual(press('instrument', 'ArrowRight'), { focus: undefined });
  assert.deepEqual(press('started', 'Escape'), { focus: undefined });
  assert.deepEqual(press('started', 'Enter'), { edit: 'started' });
  assert.deepEqual(press('started', 'Delete'), { remove: 'started' });
  assert.equal(press('started', 'x'), undefined);
});

test('overflow reveals the selected chip even when the bar normally shows only a count', () => {
  const widths = [60, 80, 70];
  assert.deepEqual(fitFilters(widths, 210, 30), { start: 0, end: 3 });
  assert.deepEqual(fitFilters(widths, 180, 30), { start: 0, end: 2 });
  assert.deepEqual(fitFilters(widths, 180, 30, 2), { start: 1, end: 3 });
  assert.deepEqual(fitFilters(widths, 0, 30), { start: 0, end: 0 });
  assert.deepEqual(fitFilters(widths, 0, 30, 1), { start: 1, end: 2 });
});
