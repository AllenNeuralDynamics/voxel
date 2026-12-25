import assert from 'node:assert/strict';
import { test } from 'node:test';

import { histogramPath, histogramWheelDelta, zoomHistogram } from '../src/live/histogram.ts';
import { histogramRanges } from '../src/live/overlay/histogram-ranges.ts';
import { arrange, horizontal, type Edge, type Item } from '../src/overlay/layout.ts';
import { fit, fixed } from '../src/overlay/sizing.ts';
import type { Size } from '../src/overlay/sizing.ts';

test('only Shift + scroll zooms a histogram, including browsers that switch wheel axes', () => {
  assert.equal(histogramWheelDelta({ deltaY: 20 }), 0);
  assert.equal(histogramWheelDelta({ deltaX: -20 }), 0);
  assert.equal(histogramWheelDelta({ shiftKey: true, deltaY: -12 }), -12);
  assert.equal(histogramWheelDelta({ shiftKey: true, deltaY: 0, deltaX: -12 }), -12);
  assert.equal(histogramWheelDelta({ shiftKey: true, deltaMode: 1, deltaY: 2 }), 32);
  assert.equal(histogramWheelDelta({ shiftKey: true, deltaY: 120 }), 40);
});

test('Shift + scroll zooms around the pointer and stops at the sensor limits', () => {
  const inward = histogramWheelDelta({ shiftKey: true, deltaX: -40 });
  const outward = histogramWheelDelta({ shiftKey: true, deltaY: 40 });
  const zoomed = zoomHistogram([1000, 5000], 65535, 0.25, inward);
  assert.ok(zoomed[1] - zoomed[0] < 4000);
  assert.equal(zoomed[0] + 0.25 * (zoomed[1] - zoomed[0]), 2000);
  // The span is rounded to whole intensity counts at each step.
  const [low, high] = zoomHistogram(zoomed, 65535, 0.25, outward);
  assert.ok(Math.abs(low - 1000) <= 1 && Math.abs(high - 5000) <= 1);
  assert.deepEqual(zoomHistogram([0, 65535], 65535, 0.25, outward), [0, 65535]);
});

test('zooming within a bin shows a uniform plot or clears the plot if the bin is empty', () => {
  const bins = [0, 9, 0, 0];
  const path = histogramPath(bins, 255, 75, 90);
  assert.ok(path);
  assert.equal(path, histogramPath([9], 255, 75, 90));
  assert.equal(histogramPath(bins, 255, 130, 180), '');
  assert.equal(histogramPath(null, 255, 0, 255), '');
});

const { min, max } = histogramRanges(1, 1)[0];
const { width: minWidth, height: minHeight } = min;
const { width: maxWidth } = max;
function histogramGrid(count: number, room: Size, requested: Size | null, previous?: number, edge: Edge = 'bottom') {
  const ranges = histogramRanges(count, 1);
  const current = previous === undefined ? undefined : ranges.findIndex((r) => r.columns === previous);
  const chosen = fit({ ranges, current, size: requested ?? undefined }, room, horizontal(edge) ? 'width' : 'height')!;
  return ranges[chosen.index];
}
const room = { width: 120, height: 60 };

test('side palettes prefer a column, reflow to pairs in short panels and respect a manual row', () => {
  for (const edge of ['left', 'right'] as const) {
    assert.equal(histogramGrid(4, room, null, undefined, edge).columns, 1);
    assert.equal(histogramGrid(4, { ...room, height: 2 * minHeight }, null, undefined, edge).columns, 2);
    assert.equal(histogramGrid(4, room, { width: 4 * minWidth, height: minHeight }, undefined, edge).columns, 4);
  }
});

test('automatic layout balances rows and scrolls by whole plots when space runs out', () => {
  const pairs = histogramGrid(4, { ...room, width: 3 * minWidth }, null);
  assert.deepEqual([pairs.columns, pairs.rows], [2, 2]);
  const narrow = histogramGrid(4, { width: minWidth, height: 2.5 * minHeight }, null);
  assert.deepEqual([narrow.columns, narrow.rows, narrow.min.height], [1, 2, 2 * minHeight]);
});

test('a resize follows the requested shape while keeping as many plots visible as possible', () => {
  const tall = { width: 16, height: 4 * 9 };
  assert.equal(histogramGrid(4, room, tall).columns, 1);
  assert.equal(histogramGrid(4, { ...room, height: minHeight }, tall, 1).columns, 4);
  const three = histogramGrid(3, room, { width: 2 * minWidth, height: 2 * minHeight });
  assert.equal(three.columns, 2);
  assert.ok(three.max.width >= 3 * minWidth);
});

test('a small viewer scrolls by whole plots until the user asks for a taller grid', () => {
  const bounds = { width: 540, height: 300 };
  const ranges = histogramRanges(3, 14);
  const palette: Item = { id: 'plots', edge: 'bottom', align: 'center', movable: true, resizable: true, ranges };
  const scale: Item = { id: 'scale', edge: 'bottom', align: 'start', ranges: [fixed({ width: 95, height: 32 })] };
  const nav: Item = { id: 'nav', edge: 'bottom', align: 'end', ranges: [fixed({ width: 55, height: 70 })] };
  const box = () => arrange(bounds, [scale, nav, palette], 12).get('plots')!;
  const automatic = box();
  assert.equal(automatic.y + automatic.height, bounds.height);
  assert.equal(ranges[automatic.index].rows, 1);
  assert.equal(ranges[automatic.index].columns, 2);
  palette.size = { width: 350, height: 125 };
  assert.equal(box().height, 125);
  palette.size = { width: 350, height: 220 };
  assert.equal(ranges[box().index].rows, 2);
  assert.equal(box().height, 220);
});

test('dragging near the boundary between layouts keeps the previous layout until the other fits better', () => {
  const near = { width: maxWidth, height: 2 * minHeight + 0.25 };
  assert.equal(histogramGrid(2, room, near, 1).columns, 1);
  assert.equal(histogramGrid(2, room, near, 2).columns, 2);
  assert.equal(histogramGrid(2, room, { ...near, height: 2 * minHeight + 1 }, 2).columns, 1);
});
test('dragging between grid arrangements follows every pixel without snapping the other dimension', () => {
  const rem = 14;
  for (const count of [2, 3, 4]) {
    const ranges = histogramRanges(count, rem);
    const room = { width: 1600, height: 900 };
    let current = 0;
    function pull(width: number, height: number) {
      const size = { width, height };
      const next = fit({ ranges, current, size }, room, 'width')!;
      assert.deepEqual({ width: next.width, height: next.height }, size);
      current = next.index;
    }
    for (let width = minWidth * rem; width <= count * 16 * rem; width++) pull(width, 9 * rem);
    for (let height = 9 * rem; height <= count * 9 * rem; height++) pull(16 * rem, height);
    for (let height = count * 9 * rem; height >= 9 * rem; height--) pull(16 * rem, height);
  }
});
