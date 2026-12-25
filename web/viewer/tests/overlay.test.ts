import assert from 'node:assert/strict';
import { test } from 'node:test';

import { destination, reorder, resize, resizeCorner, sized } from '../src/overlay/interaction.ts';
import {
  alignments,
  arrange,
  edges,
  horizontal,
  resolve,
  type Edge,
  type Frame,
  type Item,
  type Layout
} from '../src/overlay/layout.ts';
import { fixed } from '../src/overlay/sizing.ts';

const space = { width: 820, height: 610 };
const gap = 12;
function panel(id: string, edge: Edge = 'bottom'): Item {
  return {
    id,
    edge,
    align: 'center',
    movable: true,
    resizable: true,
    ranges: [{ min: { width: 100, height: 56 }, ideal: { width: 160, height: 100 }, max: space }]
  };
}

function assertClear(boxes: Frame[]) {
  for (const [i, a] of boxes.entries()) {
    assert.ok(a.x >= 0 && a.y >= 0 && a.x + a.width <= space.width && a.y + a.height <= space.height);
    for (const b of boxes.slice(0, i)) {
      assert.ok(
        a.x + a.width + gap <= b.x ||
          b.x + b.width + gap <= a.x ||
          a.y + a.height + gap <= b.y ||
          b.y + b.height + gap <= a.y
      );
    }
  }
}

test('all twelve destinations accept a drop. The middle of the canvas does not', () => {
  const item = panel('p');
  for (const edge of edges)
    for (const [index, align] of alignments.entries()) {
      const x = edge === 'left' ? 3 : edge === 'right' ? 817 : ((index + 0.5) * 820) / 3;
      const y = edge === 'top' ? 3 : edge === 'bottom' ? 607 : ((index + 0.5) * 610) / 3;
      const drop = destination(space, [item], new Map(), 'p', x, y)!;
      assert.deepEqual(drop, { edge, align, index: 0 });
      const next = resolve(item, reorder({}, [item], 'p', drop));
      const frame = arrange(space, [next], gap).get('p')!;
      const row = horizontal(edge);
      assert.equal(row ? frame.x : frame.y, ((row ? 660 : 510) * index) / 2);
      assert.equal(row ? frame.y : frame.x, edge === 'left' || edge === 'top' ? 0 : row ? 510 : 660);
    }
  assert.equal(destination(space, [], new Map(), 'p', 400, 300), undefined);
  assert.equal(destination(space, [], new Map(), 'p', -40, 200), undefined);
});

test('sorting uses the original rectangles, within a destination and across edges', () => {
  const list = [panel('a'), panel('b'), panel('c', 'left')];
  const before = arrange(space, list, gap);
  const b = before.get('b')!;
  const target = destination(space, list, before, 'c', b.x + 8, b.y + 60)!;
  assert.deepEqual(target, { edge: 'bottom', align: 'center', index: 1 });
  const layout = reorder({}, list, 'c', target);
  const next = list.map((i) => resolve(i, layout));
  const preview = arrange(space, next, gap);
  assert.deepEqual([...preview.keys()], ['a', 'c', 'b']);
  assert.deepEqual(arrange(space, list, gap), before);
  const sorted = reorder(layout, next, 'b', { ...target, index: 0 });
  assert.deepEqual(
    [
      ...arrange(
        space,
        list.map((i) => resolve(i, sorted)),
        gap
      ).keys()
    ],
    ['b', 'a', 'c']
  );
});

test('a centered item follows the pointer until the dragged side hits a neighbor', () => {
  const item = panel('a');
  const corner: Item = { id: 'scale', edge: 'bottom', align: 'start', ranges: [fixed({ width: 260, height: 40 })] };
  const items = [corner, item];
  const frames = arrange(space, items, gap);
  const pull = (dx: number, dy: number) => resize(space, items, frames, item, dx, dy, gap);
  assert.deepEqual(pull(10, -10), { width: 180, height: 110 });
  assert.equal(pull(200, 0).width, 418);
  item.resizable = 'horizontal';
  assert.deepEqual(pull(10, -40), { width: 180, height: 100 });
  item.resizable = 'vertical';
  assert.deepEqual(pull(50, -40), { width: 160, height: 140 });
});
test('small bounds never change requested sizes. Each orientation and content key can reset independently', () => {
  const p = panel('p');
  p.sizeKey = '4';
  let layout: Layout = sized({}, p, { width: 600, height: 120 });
  const narrow = arrange({ width: 300, height: 160 }, [resolve(p, layout)], gap);
  assert.equal(narrow.get('p')?.width, 300);
  assert.equal(arrange(space, [resolve(p, layout)], gap).get('p')?.width, 600);
  layout = reorder(layout, [p], 'p', { edge: 'left', align: 'center', index: 0 });
  const side = resolve(p, layout);
  assert.equal(side.size, undefined);
  layout = sized(layout, side, { width: 125, height: 300 });
  assert.equal(resolve({ ...p, sizeKey: '3' }, layout).size, undefined);
  layout = sized(layout, side);
  assert.equal(resolve(p, layout).size, undefined);
  assert.equal(layout.p.sizes?.['horizontal/4'].width, 600);
});

test('a caller can lock placement or size independently without losing a saved layout', () => {
  const item = panel('channels', 'bottom');
  const moved = reorder({}, [item], item.id, { edge: 'top', align: 'end', index: 0 });
  const size = { width: 320, height: 130 };
  const saved = sized(moved, resolve(item, moved), size);
  const frame = (movable: boolean, resizable: boolean) =>
    arrange(space, [resolve({ ...item, movable, resizable }, saved)], gap).get(item.id);

  assert.deepEqual(frame(false, true), { x: 250, y: 480, ...size, index: 0 });
  assert.deepEqual(frame(true, false), { x: 660, y: 0, width: 160, height: 100, index: 0 });
  assert.deepEqual(frame(true, true), { x: 500, y: 0, ...size, index: 0 });
});

test('resize accounts for differently sized neighbors aligned to the far edge', () => {
  for (const edge of ['bottom', 'right'] as const) {
    const a = panel('a', edge),
      b = panel('b', edge);
    b.size = { width: 210, height: 130 };
    const initial = arrange(space, [a, b], gap);
    const size = resize(space, [a, b], initial, a, 15, 15, gap);
    assert.equal(edge === 'bottom' ? size.width : size.height, edge === 'bottom' ? 190 : 130);
  }
});

test('all edge combinations avoid each other and fixed corners', () => {
  const corners: Item[] = [];
  for (const edge of ['top', 'bottom'] as const)
    for (const align of ['start', 'end'] as const) {
      corners.push({ id: edge + align, edge, align, ranges: [fixed({ width: 95, height: 75 })] });
    }
  for (const a of edges)
    for (const b of edges)
      for (const c of edges) {
        const items = [...corners, panel('a', a), panel('b', b), panel('c', c)];
        const boxes = arrange(space, items, gap);
        assert.equal(boxes.size, items.length);
        assertClear([...boxes.values()]);
      }
});
test('the middle group wraps inside the two fixed corners on a narrow edge', () => {
  const row: Item[] = [
    { id: 'a', edge: 'bottom', align: 'start', ranges: [fixed({ width: 100, height: 45 })] },
    { id: 'b', edge: 'bottom', align: 'end', ranges: [fixed({ width: 100, height: 45 })] },
    panel('c')
  ];
  const frames = arrange({ width: 270, height: 200 }, row, gap);
  assert.equal(frames.get('c')?.y, 43);
  assertClear([...frames.values()]);
});

test('one grip faces the canvas and stays on the trailing end unless anchored there', () => {
  for (const align of alignments) {
    const end = align === 'end';
    assert.equal(resizeCorner({ edge: 'bottom', align }), end ? 'top-left' : 'top-right');
    assert.equal(resizeCorner({ edge: 'top', align }), end ? 'bottom-left' : 'bottom-right');
    assert.equal(resizeCorner({ edge: 'left', align }), end ? 'top-right' : 'bottom-right');
    assert.equal(resizeCorner({ edge: 'right', align }), end ? 'top-left' : 'bottom-left');
  }
});

test('the single grip grows away from each anchored end', () => {
  for (const edge of edges) {
    for (const align of ['start', 'end'] as const) {
      const item = { ...panel('a', edge), align };
      const frames = arrange(space, [item], gap);
      const along = align === 'start' ? 20 : -20;
      const dx = horizontal(edge) ? along : edge === 'left' ? 10 : -10;
      const dy = horizontal(edge) ? (edge === 'top' ? 10 : -10) : along;
      assert.deepEqual(
        resize(space, [item], frames, item, dx, dy, gap),
        horizontal(edge) ? { width: 180, height: 110 } : { width: 170, height: 120 }
      );
    }
  }
});
