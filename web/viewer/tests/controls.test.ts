import assert from 'node:assert/strict';
import { test } from 'node:test';

import { scaleBar } from '../src/controls/scale.ts';
import { resize as pull } from '../src/overlay/interaction.ts';
import { arrange, type Item, type Edge } from '../src/overlay/layout.ts';
import { isSize, preferredSize } from '../src/overlay/sizing.ts';
import { tooltipPosition } from '../src/scene/controls/hover.ts';

function resize(size: { width: number; height: number }, edge: Edge, dx: number, dy: number) {
  const root = { width: 1000, height: 600 };
  const item: Item = {
    id: 'p',
    movable: true,
    resizable: true,
    edge,
    align: 'center',
    ranges: [{ min: { width: 1, height: 1 }, ideal: size, max: root }]
  };
  return pull(root, [item], arrange(root, [item], 12), item, dx, dy, 12);
}
const start = { width: 320, height: 120 };

test('the top grip follows the pointer while the center and bottom stay fixed', () => {
  const wider = { width: 400, height: 160 };
  assert.deepEqual(resize(start, 'bottom', 40, -40), wider);
  assert.deepEqual(resize(wider, 'bottom', -40, 40), start);
});

test('the bottom grip grows downwards and dragging past the opposite edge keeps CSS sizes valid', () => {
  assert.deepEqual(resize(start, 'top', -10, 10), { width: 300, height: 130 });
  assert.deepEqual(resize(start, 'top', -500, -500), { width: 1, height: 1 });
});

test('resizing one dimension in a small slot preserves the preferred size on the other axis', () => {
  const saved = { width: 800, height: 200 };
  assert.deepEqual(preferredSize(saved, start, { width: 320, height: 140 }), { width: 800, height: 140 });
  assert.deepEqual(preferredSize(saved, start, { width: 250, height: 120 }), { width: 250, height: 200 });
  assert.equal(preferredSize(null, start, start), null);
  assert.deepEqual(preferredSize(null, start, { width: 160, height: 100 }), { width: 160, height: 100 });
});

test('only finite positive preferences can override automatic sizing', () => {
  assert.ok(isSize(start));
  for (const bad of [
    null,
    {},
    { ...start, width: -1 },
    { ...start, height: 0 },
    { ...start, width: Infinity },
    { ...start, height: '10' }
  ]) {
    assert.equal(isSize(bad), false);
  }
});

test('zoom changes physical units while keeping the label calibrated in CSS pixels', () => {
  assert.deepEqual(scaleBar(0.1, 600), { pixels: 100, label: '1 mm' });
  assert.deepEqual(scaleBar(2, 600), { pixels: 100, label: '50 µm' });
  assert.deepEqual(scaleBar(200, 600), { pixels: 100, label: '500 nm' });
});

test('tooltips stay inside the pane without covering the pointer', () => {
  const width = 160;
  const height = 48;
  for (const [x, y, paneWidth] of [
    [8, 10, 420],
    [410, 225, 420],
    [90, 130, 180]
  ]) {
    const { left, top } = tooltipPosition([x, y], width, height, paneWidth, 240);
    assert.ok(left >= 0 && left + width <= paneWidth);
    assert.ok(top >= 0 && top + height <= 240);
    assert.ok(x < left || x > left + width || y < top || y > top + height);
  }
});
