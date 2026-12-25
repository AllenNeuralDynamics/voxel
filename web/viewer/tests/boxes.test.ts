import assert from 'node:assert/strict';
import { test } from 'node:test';

import { fit, orientation, orbit, type Camera } from '../src/scene/camera/camera.ts';
import { drawOrder, itemRows, highlightRows } from '../src/scene/layer.ts';
import {
  boxGeometry,
  bounds,
  boxCorners,
  boxFromBounds,
  snapshot,
  type VolumeBox
} from '../src/scene/layers/boxes/geometry.ts';
import { boxPrimitive, boxStyles, boxStyle } from '../src/scene/layers/boxes/layer.ts';
import { packBoxes, packOrder, packStyles, packStyle } from '../src/scene/layers/boxes/packing.ts';
import { firstIntersection } from '../src/scene/scene.ts';

function pick(boxes: readonly VolumeBox[], camera: Camera, x: number, y: number) {
  const hit = firstIntersection([boxPrimitive({ geometry: boxGeometry(boxes) })], camera, x, y);
  return hit && boxes[hit.index];
}

const plane: VolumeBox = {
  id: 'plane',
  label: 'Plane',
  center: [0, 0, 0],
  edges: [
    [0, 0, 0],
    [0, -80, 0],
    [160, 0, 0]
  ],
  color: [1, 0, 0]
};
const viewport = { width: 400, height: 300 };

test('axis ranges preserve direction and collapsed axes in the shared box basis', () => {
  const box = boxFromBounds({ x: [4, -2], y: [-10, -10], z: [8, 20] });
  assert.deepEqual(box.center, [1, -10, 14]);
  assert.deepEqual(box.edges, [
    [-6, 0, 0],
    [0, 0, 0],
    [0, 0, 12]
  ]);
  const corners = boxCorners(box);
  assert.deepEqual([...corners[0]], [4, -10, 8]);
  assert.deepEqual([...corners[7]], [-2, -10, 20]);
  assert.deepEqual(bounds([{ ...plane, ...box }], orientation('XY')), { lo: [-2, -10, 8], hi: [4, -10, 20] });
});

test('an edge-on frame has a constant CSS hit radius in either side view', () => {
  for (const view of ['XZ', 'YZ'] as const) {
    const rotation = orientation(view);
    const fitted = fit(bounds([plane], rotation), rotation, viewport);
    for (const scale of [1, 10]) {
      const camera = { ...fitted, scale };
      const end = scale * (view === 'XZ' ? 80 : 40);
      assert.equal(pick([plane], camera, 0, 2), plane);
      assert.equal(pick([plane], camera, end, 0), plane);
      assert.equal(pick([plane], camera, 0, 4), undefined);
      assert.equal(pick([plane], camera, -end - 4, 0), undefined);
    }
  }
});

test('a tilted edge-on detector spans both projected basis vectors', () => {
  const tilted: VolumeBox = {
    ...plane,
    edges: [
      [60, 60, 0],
      [-40, 40, 0],
      [0, 0, 0]
    ]
  };
  const camera = fit(undefined, orientation('XZ'), viewport);
  assert.equal(pick([tilted], camera, 49, 1), tilted);
  assert.equal(pick([tilted], camera, -54, 0), undefined);
  const oblique = orbit(camera, 0, 0.2);
  assert.equal(pick([tilted], oblique, 0, 0), tilted);
  assert.equal(pick([tilted], oblique, 49, 9), undefined);
});

test('snapshots keep picking and uploads consistent across edits to nested coordinates and colors', () => {
  const center: [number, number, number] = [0, 0, 0];
  const edge: [number, number, number] = [160, 0, 0];
  const color: [number, number, number] = [1, 0, 0];
  const input: VolumeBox[] = [{ ...plane, center, edges: [edge, plane.edges[1], plane.edges[0]], color }];
  const before = snapshot(input);
  center[0] = 300;
  edge[0] = 40;
  color[2] = 1;
  const after = snapshot(input);
  const camera = fit(undefined, orientation('XY'), viewport);
  assert.equal(pick(before, camera, 70, 0)?.id, 'plane');
  assert.equal(pick(after, camera, 70, 0), undefined);
  assert.equal(pick(after, camera, 305, 0)?.id, 'plane');
  const old = packBoxes(before);
  const updated = packBoxes(after);
  assert.equal(old.origin[0], 0);
  assert.equal(updated.origin[0], 300);
  assert.equal(old.data[0], -80);
  assert.equal(updated.data[0], -20);
  assert.equal(packStyles(before, boxStyles(before))[2], 0);
  assert.equal(packStyles(after, boxStyles(after))[2], 1);
});

test('GPU packing rebases corners and face distances before rounding', () => {
  const boxes: VolumeBox[] = [
    { ...plane, center: [1e8, 0, 0] },
    { ...plane, center: [1e8 + 0.25, 0, 0] },
    { ...plane, id: 'next', center: [1e8 - 5, 0, 0] }
  ];
  const { data } = packBoxes(boxes);
  assert.equal(data.length, 132);
  assert.deepEqual([...data.subarray(0, 3)], [-80, 40, 0]);
  assert.deepEqual([...data.subarray(8, 11)], [-80, -40, 0]);
  assert.deepEqual([...data.subarray(44, 47)], [-79.75, 40, 0]);
  const rebased = packBoxes(boxes, [1e8 - 5, 0, 0]);
  assert.equal(rebased.data[0], -75);
  assert.equal(rebased.data[44], -74.75);
  const large = { ...plane, ...boxFromBounds({ x: [0, 1e8], y: [-10, 10], z: [-200, 200] }) };
  assert.equal(packBoxes([large], [1e8 - 0.125, 0, 0]).data[4], 0.125);
  const stack: VolumeBox = {
    ...plane,
    center: [1e8 + 0.25, 0, 0],
    edges: [
      [2, 0, 0],
      [0, 1, 0],
      [0, 0, 1]
    ]
  };
  const packed = packBoxes([stack], [1e8, 0, 0]);
  assert.equal(packed.data[3], -0.75);
  assert.equal(packed.data[35], 1.25);
});

test('priority keeps equal rows stable and reverses outlines without moving source data', () => {
  const boxes = snapshot(['a', 'b', 'c', 'd', 'b'].map((id) => ({ ...plane, id })));
  assert.equal(drawOrder(boxes), undefined);
  assert.equal(drawOrder(boxes, 7), undefined);
  const order = drawOrder(boxes, (box) => (box.id === 'b' ? 2 : box.id === 'd' ? 1 : 0));
  assert.deepEqual([...packOrder(boxes, order)], [1, 2, 4, 0, 3, 3, 0, 4, 2, 1]);
  assert.deepEqual(
    boxes.map((box) => box.id),
    ['a', 'b', 'c', 'd', 'b']
  );
});

test('edge-on depth follows the near detector edge, even with an intervening stack', () => {
  const camera = fit(undefined, orientation('XZ'), viewport);
  const stack: VolumeBox = {
    ...plane,
    id: 'stack',
    center: [0, -20, 0],
    edges: [
      [60, 0, 0],
      [0, 10, 0],
      [0, 0, 10]
    ]
  };
  // The detector spans Y=-40…40. Its front edge is closer than the stack at Y=-25.
  assert.equal(pick([stack, plane], camera, 0, 0), plane);
  assert.equal(pick([stack, plane], camera, 0, 4), stack);
});

test('only matching footprints resolve highlight accessors and inherit their own base paint', () => {
  const data = [plane, { ...plane, id: 'other' }, plane];
  const rows = itemRows(boxGeometry(data));
  const styles = boxStyles(data, { stroke: (_, i) => ({ opacity: 0.5, width: i + 1, dash: [2, 4] }), fill: false });
  const calls: number[] = [];
  const highlighted = highlightRows(rows, 'plane', (i) =>
    boxStyle(
      data[i],
      i,
      {
        color: (_, index) => {
          calls.push(index);
          return [0, 1, 0];
        },
        stroke: { opacity: 1 }
      },
      styles.items[i]
    )
  );
  assert.deepEqual(calls, [0, 2]);
  assert.deepEqual([...packStyle(highlighted!.get(2)!)], [0, 1, 0, 0, 0, 1, 0, 1, 3, 2, 4, 0]);
  assert.equal(highlighted?.get(0)?.width, 1);
  assert.equal(styles.items[2].strokeOpacity, 0.5);
  assert.equal(
    highlightRows(rows, 'missing', () => assert.fail()),
    undefined
  );
});

test('an explicit highlight can reveal a disabled fill or outline without changing the base', () => {
  const base = boxStyle(plane, 0, { fill: false, stroke: false });
  const outline = boxStyle(plane, 0, { stroke: { width: 2 } }, base);
  assert.equal(outline.strokeOpacity, 1);
  assert.equal(outline.width, 2);
  assert.equal(outline.fillOpacity, 0);
  const fill = boxStyle(plane, 0, { fill: { color: [1, 0, 0] } }, base);
  assert.equal(fill.fillOpacity, 1);
  assert.equal(fill.strokeOpacity, 0);
  assert.equal(base.fillOpacity, 0);
});

test('paint follows source rows through duplicate IDs and projection filtering', () => {
  const rows = [{ complete: true }, { complete: false }];
  const boxes = snapshot([plane, plane]);
  const styles = boxStyles(rows, {
    color: (_, i) => [i, 0, 1],
    fill: (row) => (row.complete ? { color: [0, 1, 0], opacity: 0.5 } : false),
    stroke: (row) => (row.complete ? false : { width: 1.5, dash: [5, 3] })
  });
  assert.deepEqual([...packStyles([boxes[1]], styles)], [1, 0, 1, 0, 1, 0, 1, 1, 1.5, 5, 3, 0]);
  assert.deepEqual([...packStyles([boxes[0]], styles)], [0, 1, 0, 0.5, 0, 0, 1, 0, 0, 0, 0, 0]);
  assert.equal(boxStyles(rows).items[0].width, 1);
});
