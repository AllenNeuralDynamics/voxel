import assert from 'node:assert/strict';
import { test } from 'node:test';

import { vec3d } from 'wgpu-matrix';

import { scaleBar } from '../src/controls/scale.ts';
import { interpolate } from '../src/scene/camera/animation.ts';
import {
  intersectPlane,
  nearestPlane,
  project,
  stagePlane,
  orbit,
  orientation,
  pan,
  zoom,
  type Camera,
  type Viewport
} from '../src/scene/camera/camera.ts';
import { resolveOrientations } from '../src/scene/camera/orientations.ts';
import { projectedHull, rectCorners, type Vec3 } from '../src/scene/geometry.ts';
import { placeLabels } from '../src/scene/html-placement.ts';
import { createPrimitive, drawOrder, interactionMask, primitiveEvents } from '../src/scene/layer.ts';
import { bounds, boxCorners, boxFromBounds, boxGeometry, type VolumeBox } from '../src/scene/layers/boxes/geometry.ts';
import { boxPrimitive } from '../src/scene/layers/boxes/layer.ts';
import { lineGeometry, screenLines, type LineContent } from '../src/scene/layers/lines.ts';
import { pointGeometry, markers } from '../src/scene/layers/points.ts';
import { cursorAt, frameScene, Framing, parseCamera, firstIntersection, hitTest, toHit } from '../src/scene/scene.ts';

function frameBoxes(boxes: VolumeBox[], rotation: Camera['rotation'], size: Viewport) {
  return frameScene(bounds(boxes, rotation), rotation, size);
}

const tilted: VolumeBox = {
  id: 'a',
  label: 'A',
  color: [1, 1, 1],
  center: [31000, -10500, 2000],
  edges: [
    [-18, 0, 0],
    [0, 12, 0],
    [4, 0, -8]
  ]
};

function close(value: number, expected: number) {
  assert.ok(Math.abs(value - expected) < 1e-7, value + ' vs ' + expected);
}

function screen(camera: Camera, world: readonly number[]) {
  const [x, y] = vec3d.transformQuat(vec3d.subtract(world, camera.center), camera.rotation);
  return [x * camera.scale, -y * camera.scale] as const;
}

test('wireframes suppress coincident edges in both face views and show the scan range obliquely', () => {
  const geometry = lineGeometry(
    [
      {
        id: 'region',
        segments: [
          [
            [0, 0, 0],
            [0, 0, 5]
          ],
          [
            [10, 0, 0],
            [10, 0, 5]
          ],
          [
            [0, 0, 0],
            [10, 0, 0]
          ],
          [
            [10, 0, 5],
            [0, 0, 5]
          ],
          [
            [4, 5, 0],
            [4, 5, 5]
          ]
        ]
      }
    ],
    () => 1
  );
  const content = { geometry, styles: [{ width: 1, opacity: 0.5 }], display: { opacity: 0.8 } };
  const frame = (rotation: Camera['rotation']) => ({
    camera: { rotation, center: vec3d.create(), scale: 2 },
    width: 400,
    height: 300
  });
  for (const reverse of [true, false]) {
    const lines = screenLines(content, frame(orientation('XY', reverse)));
    assert.equal(lines.length, 2);
    assert.equal(lines[0].opacity, 0.4);
    assert.equal(lines[1].start, lines[1].end);
    assert.ok(lines[1].width > 1);
  }
  assert.equal(screenLines(content, frame(orientation('3D'))).length, 5);
  assert.deepEqual(geometry.world, { lo: [0, 0, 0], hi: [10, 5, 5] });
  const layer = createPrimitive({ kind: 'lines', content });
  const view = frame(orientation('XY'));
  assert.equal(hitTest([layer], view, [210, 150])[0].itemId, 'region');
  const guide = createPrimitive({ kind: 'lines', content: { ...content, display: { interactive: false } } });
  assert.equal(hitTest([guide], view, [210, 150]).length, 0);
});

test('each segment keeps its direction across return passes, zoom and reverse views', () => {
  const a: Vec3 = [0, -50, 0],
    b: Vec3 = [0, 50, 0];
  const geometry = lineGeometry(
    [
      {
        id: 'path',
        segments: [
          [a, b],
          [b, a],
          [a, b]
        ]
      }
    ],
    () => 1
  );
  const content: LineContent = {
    geometry,
    styles: [{ dash: [4, 4], markers: [{ shape: 'arrow', at: 0.65 }] }]
  };
  const view = (scale: number, rotation = orientation('XY')) => ({
    width: 200,
    height: 200,
    camera: { rotation, center: vec3d.create(), scale }
  });
  for (const reverse of [false, true]) {
    for (const scale of [0.5, 1, 2]) {
      const frame = view(scale, orientation('XY', reverse));
      const [line, ...arrows] = screenLines(content, frame);
      assert.deepEqual(line.dash, [4, 4]);
      assert.equal(arrows.length, 2);
      for (const [i, arrow] of arrows.entries()) {
        const direction = (i ? -1 : 1) * (reverse ? 1 : -1);
        assert.ok(arrow.arrow);
        assert.equal(arrow.dash, undefined);
        assert.equal(arrow.end[1] - arrow.start[1], 6 * direction);
        assert.equal((arrow.start[1] + arrow.end[1]) / 2, 100 + 15 * direction * scale);
      }
    }
  }
  assert.equal(
    screenLines(content, view(0.1)).some((edge) => edge.arrow),
    false
  );
  assert.equal(
    screenLines(content, view(1, orientation('XZ'))).some((edge) => edge.arrow),
    false
  );
});

test('polyline markers use physical distance even when a leg projects to a point', () => {
  const points: Vec3[] = [
    [0, 0, 0],
    [0, 0, 30],
    [0, 0, 30],
    [90, 0, 30]
  ];
  const geometry = lineGeometry([{ id: 'bend', points }], () => 1);
  const content: LineContent = {
    geometry,
    styles: [{ markers: [0, 0.5, 1].map((at) => ({ shape: 'arrow', at })) }]
  };
  for (const plane of ['XY', 'XZ', '3D'] as const) {
    const frame = {
      width: 300,
      height: 300,
      camera: { rotation: orientation(plane), center: vec3d.create(), scale: 1 }
    };
    const arrows = screenLines(content, frame).filter((edge) => edge.arrow);
    const centers: Vec3[] = [points[0], [30, 0, 30], points[3]];
    if (plane === 'XY') centers.shift();
    assert.equal(arrows.length, centers.length);
    arrows.forEach(({ start, end }, i) => {
      const [x, y] = project(frame, centers[i]);
      close((start[0] + end[0]) / 2, x);
      close((start[1] + end[1]) / 2, y);
    });
  }
});

test('closing a polyline includes the return edge in both picking and marker distance', () => {
  const points: Vec3[] = [
    [0, 0, 0],
    [30, 0, 0],
    [30, 40, 0]
  ];
  const frame = { width: 200, height: 200, camera: { rotation: orientation('XY'), center: vec3d.create(), scale: 1 } };
  for (const closed of [false, true]) {
    const geometry = lineGeometry([{ id: 'loop', points, closed }], () => 1);
    const content: LineContent = { geometry, styles: [{ markers: [{ shape: 'arrow', at: 0.75 }] }] };
    const layer = createPrimitive({ kind: 'lines', content });
    assert.equal(hitTest([layer], frame, [118, 76]).length, Number(closed));
    const edges = screenLines(content, frame);
    assert.equal(edges.length, closed ? 4 : 3);
    const marker = edges.at(-1)!;
    const center = marker.start.map((p, i) => (p + marker.end[i]) / 2);
    assert.deepEqual(center, closed ? [118, 76] : [130, 77.5]);
  }
});

test('a tilted detector swept across travel has a flat top view and clipped corners from the side', () => {
  const stops = boxCorners(boxFromBounds({ x: [0, 100], y: [0, 60], z: [0, 40] }));
  const detector = rectCorners({
    center: [5, -1, 3],
    edges: [
      [20, 0, 10],
      [0, 6, 0]
    ]
  });
  const hull = stops.flatMap(([x, y, z]) => detector.map(([a, b, c]): Vec3 => [x + a, y + b, z + c]));
  const geometry = lineGeometry([{ id: 'reach', ...projectedHull(hull) }], () => 1);
  const content = { geometry, styles: [{ width: 1 }] };
  const frame = (rotation: Camera['rotation']) => ({
    camera: { rotation, center: vec3d.create(55, 29, 23), scale: 2 },
    width: 400,
    height: 300
  });
  assert.deepEqual(geometry.world, { lo: [-5, -4, -2], hi: [115, 62, 48] });
  const top = frame(orientation('XY'));
  assert.equal(screenLines(content, top).length, 4);
  for (const reverse of [false, true]) {
    const lines = screenLines(content, frame(orientation('XZ', reverse)));
    assert.equal(lines.length, 6);
    assert.equal(
      lines.filter(({ start, end }) => Math.abs(start[0] - end[0]) > 1 && Math.abs(start[1] - end[1]) > 1).length,
      2
    );
  }
  const layer = createPrimitive({ kind: 'lines', content });
  const side = frame(orientation('XZ'));
  assert.equal(hitTest([layer], side, [200, 150]).length, 0);
  assert.equal(hitTest([layer], side, [80, 150])[0].itemId, 'reach');
  assert.equal(hitTest([layer], side, [80, 100]).length, 0);
  // A second viewer and a change in scale must not change which edges the first viewer picks.
  top.camera.scale = 0.5;
  top.camera.center = vec3d.create(80, 40, 0);
  const outline = screenLines(content, top);
  assert.equal(outline.length, 4);
  for (const { start, end } of outline) {
    const middle = [(start[0] + end[0]) / 2, (start[1] + end[1]) / 2] as const;
    assert.equal(hitTest([layer], top, middle)[0]?.itemId, 'reach');
  }
  assert.equal(screenLines(content, side).length, 6);
});

test('labels stay just outside the projected box through fractional zoom, reversal and orbit', () => {
  const position = boxFromBounds({ x: [-24, 39], y: [-15, 26], z: [-11, 7] });
  const label = { anchor: { position, placement: 'top-start' as const }, width: 64, height: 24 };
  for (const rotation of [orientation('XY'), orientation('XY', true), orientation('3D')]) {
    for (const scale of [0.64, 1.19, 2.72]) {
      const frame = { width: 640, height: 480, camera: { center: vec3d.create(), rotation, scale } };
      const corners = boxCorners(position).map((p) => project(frame, p));
      const box = placeLabels(frame, [label], 64).get(label)!;
      assert.equal(box.bottom, Math.floor(Math.min(...corners.map((p) => p[1]))));
      const [x] = corners.reduce((a, b) => (a[1] <= b[1] ? a : b));
      assert.ok(box.left <= x + 1 && box.right >= x - 1);
    }
  }
});

test('a line label follows the first visible scan without a camera footprint', () => {
  const position = [-500, 35].map((x) => ({
    segments: [
      [
        [x, 0, 0],
        [x, 0, 80]
      ]
    ] as const
  }));
  const label = { anchor: { position, placement: 'top-start' as const }, width: 44, height: 16 };
  const frame = { width: 400, height: 300, camera: { center: vec3d.create(), rotation: orientation('XY'), scale: 1 } };
  const placed = placeLabels(frame, [label]).get(label)!;
  const [x, y] = project(frame, position[1].segments[0][0]);
  assert.equal(placed.bottom, y);
  assert.ok(placed.left <= x && placed.right >= x);
});

test('coincident anchors avoid the toolbar and each other, and leave the scene when panned out', () => {
  const camera = { center: vec3d.create(), rotation: orientation('XY'), scale: 1 };
  const frame = { width: 500, height: 400, camera };
  const position = boxFromBounds({ x: [-20, 20], y: [40, 130], z: [0, 60] });
  const anchor = { position, placement: 'top-start' as const };
  const a = { anchor, width: 72, height: 26 };
  const b = { ...a };
  const placed = placeLabels(frame, [a, b], 64);
  const first = placed.get(a)!;
  const second = placed.get(b)!;
  assert.ok(first.top >= 64 && second.top >= 64);
  assert.ok(first.bottom <= second.top || second.bottom <= first.top);
  assert.equal(placeLabels({ ...frame, camera: pan(camera, 600, 0) }, [a, b]).size, 0);
});

test('plain point anchors still center their content and separate coincident labels', () => {
  const frame = { width: 500, height: 400, camera: { center: vec3d.create(), rotation: orientation('XY'), scale: 1 } };
  const a = { anchor: { position: [0, 0, 0] as const }, width: 72, height: 26 };
  const b = { ...a };
  const placed = placeLabels(frame, [a, b]);
  const center = placed.get(a)!;
  assert.equal(center.left + center.right, frame.width);
  assert.equal(center.top + center.bottom, frame.height);
  assert.ok(placed.get(b)!.top >= center.bottom || placed.get(b)!.bottom <= center.top);
});

test('nearest plane remains available when the camera tilts away from an exact editing plane', () => {
  for (const plane of ['XY', 'XZ', 'YZ'] as const) {
    for (const reverse of [true, false]) {
      const rotation = orientation(plane, reverse);
      assert.equal(stagePlane(rotation), plane);
      assert.equal(nearestPlane(rotation), plane);
      const tilted = orbit({ center: vec3d.create(), rotation, scale: 1 }, 0.4, -0.25);
      assert.equal(stagePlane(tilted.rotation), undefined);
      assert.equal(nearestPlane(tilted.rotation), plane);
    }
  }
  assert.equal(nearestPlane(orientation('3D')), 'XZ');
});

test('an active label takes precedence, stays under a drag and reserves its new position', () => {
  const frame = { width: 500, height: 400, camera: { center: vec3d.create(), rotation: orientation('XY'), scale: 1 } };
  const position = boxFromBounds({ x: [-30, 30], y: [-20, 20], z: [0, 10] });
  const a = { anchor: { position, placement: 'top-start' as const }, width: 72, height: 26 };
  const b = { ...a, anchor: { ...a.anchor, priority: true } };
  const labels = placeLabels(frame, [a, b]);
  assert.ok(labels.get(b)!.bottom < 180);
  assert.ok(labels.get(a)!.top >= 220);
  const moving = { ...b, anchor: { ...b.anchor, pinned: [210, 154] as const } };
  const dragged = placeLabels(frame, [a, moving]);
  assert.deepEqual(dragged.get(moving), { left: 210, right: 282, top: 154, bottom: 180 });
  assert.ok(dragged.get(a)!.top >= 220);
  assert.equal(placeLabels({ ...frame, camera: pan(frame.camera, 700, 0) }, [moving]).get(moving)?.left, 210);
});

test('a manual camera survives a remount and resize only for the same scene', () => {
  const layer = boxPrimitive({ layerId: 'planned', geometry: boxGeometry([tilted]) });
  const size = { width: 800, height: 600 };
  const initial = frameBoxes([tilted], orientation('XY'), size);
  const framing = new Framing();
  framing.update(initial, [layer], size, 'session');
  framing.manual();
  const moved = pan(orbit(initial, 0.3, 0.4), 25, 38);
  const text = JSON.stringify(framing.snapshot(moved, 'custom'));
  assert.equal(parseCamera(text, 'another session'), undefined);
  const saved = parseCamera(text, 'session')!;
  assert.equal(saved.orientation, 'custom');
  assert.deepEqual(saved.camera.center, moved.center);
  assert.equal(saved.camera.scale, moved.scale);
  saved.camera.rotation.forEach((value, i) => close(value, moved.rotation[i]));
  const back = new Framing();
  back.restore('session', saved.framing);
  assert.equal(back.update(saved.camera, [layer], { width: 450, height: 400 }, 'session'), undefined);
  assert.deepEqual(back.update(initial, [layer], size, 'new'), initial);
});

test('a saved layer fit uses the current viewport and a selection saves only its pose', () => {
  const box = boxPrimitive({ layerId: 'planned', geometry: boxGeometry([tilted]) });
  const travel = boxPrimitive({ layerId: 'travel', geometry: boxGeometry([{ ...tilted, center: [0, 0, 0] }]) });
  const size = { width: 900, height: 600 };
  const initial = frameBoxes([tilted], orientation('XY'), size);
  const framing = new Framing();
  assert.equal(framing.snapshot(initial, 'XY'), undefined);
  framing.update(initial, [box, travel], size);
  const focused = framing.focus(initial, 'planned');
  const saved = parseCamera(JSON.stringify(framing.snapshot(focused, 'XY')))!;
  const back = new Framing();
  back.restore(undefined, saved.framing);
  const narrow = { width: 350, height: 550 };
  assert.deepEqual(
    back.update(saved.camera, [box, travel], narrow, undefined, ['travel']),
    frameBoxes([tilted], initial.rotation, narrow)
  );
  const selection = back.focus(saved.camera, box.layerId, [tilted.id]);
  assert.equal(back.snapshot(selection, 'XY')?.framing, 'manual');
});

test('camera poses saved before the orientation rename still restore', () => {
  const pose = { center: [0, 0, 0], rotation: [0, 0, 0, 1], scale: 1 };
  const saved = { view: 'XY', framing: 'manual', pose };
  assert.equal(parseCamera(JSON.stringify(saved))?.orientation, 'XY');
});

test('malformed camera data falls back to the initial orientation', () => {
  const pose = { center: [0, 0, 0], rotation: [0, 0, 0, 1], scale: 1 };
  const saved = { orientation: 'XY', framing: 'manual', pose };
  assert.equal(parseCamera('{'), undefined);
  assert.equal(parseCamera(JSON.stringify({ ...saved, framing: { selection: {} } })), undefined);
  for (const invalid of [{ scale: 0 }, { center: [1, 2] }, { rotation: [0, 0, 0, 0] }, { rotation: ['0', 0, 0, 1] }])
    assert.equal(parseCamera(JSON.stringify({ ...saved, pose: { ...pose, ...invalid } })), undefined);
});

test('the three planar views show the named axes increasing right and up', () => {
  for (const [plane, column, row] of [
    ['XY', 0, 1],
    ['XZ', 0, 2],
    ['YZ', 1, 2]
  ] as const) {
    const camera = frameBoxes([], orientation(plane), { width: 400, height: 400 });
    const point = [0, 0, 0];
    point[column] = 2;
    point[row] = 3;
    const [x, y] = screen(camera, point);
    close(x, 2);
    close(y, -3);
  }
});

test('the grid origin follows a pan, and a scale bar spans a physical division in each plane', () => {
  const size = { width: 770, height: 510 };
  for (const [plane, endpoint] of [
    ['XY', [1000, 0, 0]],
    ['XZ', [1000, 0, 0]],
    ['YZ', [0, 1000, 0]]
  ] as const) {
    const camera = pan({ ...frameBoxes([], orientation(plane), size), scale: 0.1 }, -37, 23);
    const frame = { camera, ...size };
    const [x, y] = project(frame, [0, 0, 0]);
    close(x, size.width / 2 - 37);
    close(y, size.height / 2 + 23);
    close(project(frame, [...endpoint])[0] - x, scaleBar(camera.scale, size.width).pixels);
  }
});

test('automatic framing prefers the first populated layer by ID, Fit all includes visible backgrounds', () => {
  const size = { width: 800, height: 600 };
  const priority = ['planned', 'specimen', 'travel'];
  const travelBox = { ...tilted, ...boxFromBounds({ x: [0, 50000], y: [-20000, 20000], z: [0, 10000] }) };
  const specimenBox = { ...tilted, ...boxFromBounds({ x: [30000, 32000], y: [-11000, -10000], z: [1000, 3000] }) };
  const display = { placement: 'background' as const, interactive: false, visible: true };
  const travel = boxPrimitive({ layerId: 'travel', geometry: boxGeometry([travelBox]), display });
  const specimen = boxPrimitive({ layerId: 'specimen', geometry: boxGeometry([specimenBox]), display: { ...display } });
  const plan = { layerId: 'planned', geometry: boxGeometry([]) };
  const planned = boxPrimitive(plan);
  const layers = [travel, planned, specimen];
  const framing = new Framing();
  const start = frameBoxes([], orientation('XY'), size);
  const empty = framing.update(start, layers, size, 'one', priority)!;
  assert.deepEqual(empty, frameBoxes([specimenBox], start.rotation, size));
  assert.equal(firstIntersection(layers, empty, 0, 0), undefined);
  plan.geometry = boxGeometry([tilted]);
  assert.equal(framing.update(empty, layers, size, 'one', priority), undefined);
  const loaded = framing.focus(empty, 'planned');
  assert.deepEqual(loaded, frameBoxes([tilted], start.rotation, size));
  assert.equal(firstIntersection(layers, loaded, 0, 0)?.primitive, planned);
  const all = framing.frame(loaded);
  close(all.center[0], 25000);
  assert.ok(all.scale < empty.scale);
  display.visible = false;
  assert.deepEqual(framing.frame(all), empty);
  assert.deepEqual(framing.focus(empty, 'planned'), loaded);
  assert.deepEqual(framing.focus(loaded, 'specimen'), empty);
  // A replacement with the same ID can have a different label, position and size.
  const replacement = boxPrimitive({
    layerId: 'specimen',
    geometry: boxGeometry([{ ...specimenBox, label: 'B', center: [1500, 0, 0] }])
  });
  assert.equal(framing.update(empty, [planned, replacement], size, 'one', priority), undefined);
  close(framing.focus(empty, 'specimen').center[0], 1500);
  display.visible = true;
  assert.equal(framing.update(empty, [travel, planned], size, 'one', priority), undefined);
  framing.manual();
  assert.equal(framing.update(loaded, [travel], size, 'one', priority), undefined);
  assert.deepEqual(framing.update(loaded, [travel], size, 'two', priority), all);
});

test('fitting clears the controls and changing padding leaves a manual camera alone until the next fit', () => {
  const viewport = { width: 396, height: 520 };
  const boxes: VolumeBox[] = [tilted, { ...tilted, id: 'b', center: [31037, -10477, 1992] }];
  const layer = boxPrimitive({ geometry: boxGeometry(boxes) });
  let padding = { x: 72, y: 56 };
  const framing = new Framing(() => padding);
  const camera = frameBoxes([], orientation('3D'), viewport);
  const standard = framing.update(camera, [layer], viewport)!;
  for (const box of boxes) {
    for (const corner of boxCorners(box)) {
      const [x, y] = project({ camera: standard, ...viewport }, corner);
      assert.ok(Math.round(x) >= padding.x && Math.round(x) <= viewport.width - padding.x);
      assert.ok(Math.round(y) >= padding.y && Math.round(y) <= viewport.height - padding.y);
    }
  }
  framing.manual();
  const moved = pan(standard, 12, 0);
  padding = { x: 16, y: 56 };
  assert.equal(framing.update(moved, [layer], viewport), undefined);
  const minimal = framing.frame(moved);
  assert.ok(minimal.scale > standard.scale);
  assert.deepEqual(minimal.center, standard.center);
});

test('pan is in CSS pixels and zoom keeps the cursor anchored after free orbit', () => {
  const camera = orbit(frameBoxes([tilted], orientation('XY'), { width: 800, height: 600 }), 0.63, 1.1);
  const point = [31002, -10501, 2003];
  const [x, y] = screen(camera, point);
  const shifted = pan(camera, 37, -29);
  const [px, py] = screen(shifted, point);
  close(px, x + 37);
  close(py, y - 29);
  const next = zoom(shifted, px, py, 3);
  const [zx, zy] = screen(next, point);
  close(zx, px);
  close(zy, py);
  close(next.scale, camera.scale * 3);
});

function pick(boxes: VolumeBox[], camera: Camera, x: number, y: number) {
  return firstIntersection([boxPrimitive({ geometry: boxGeometry(boxes) })], camera, x, y);
}

test('picking follows the front face, including through a reversed oblique stack', () => {
  const camera = frameBoxes([tilted], orientation('XY'), { width: 800, height: 600 });
  const behind: VolumeBox = { ...tilted, id: 'b', center: [31000, -10500, 1988] };
  for (const boxes of [
    [tilted, behind],
    [behind, tilted]
  ]) {
    assert.equal(pick(boxes, camera, 0, 0)?.id, 'a');
    assert.equal(pick(boxes, camera, 10 * camera.scale, 0)?.id, 'a');
    assert.equal(pick(boxes, camera, 12 * camera.scale, 0), undefined);
  }
  const flipped = orbit(camera, Math.PI, 0);
  assert.equal(pick([tilted, behind], flipped, 0, 0)?.id, 'b');
});

test('a single frame is selectable without a depth vector', () => {
  const plane: VolumeBox = { ...tilted, edges: [tilted.edges[0], tilted.edges[1], [0, 0, 0]] };
  const camera = frameBoxes([plane], orientation('3D'), { width: 420, height: 420 });
  assert.equal(pick([plane], camera, 0, 0)?.id, plane.id);
  assert.equal(pick([], camera, 0, 0), undefined);
});

test('the animated midpoint stays on the volume and interpolates zoom geometrically', () => {
  const a = frameBoxes([tilted], orientation('XZ'), { width: 720, height: 550 });
  const b = frameBoxes([tilted], orientation('YZ'), { width: 720, height: 550 });
  const middle = interpolate(a, b, 0.5);
  const [x, y] = screen(middle, tilted.center);
  close(x, 0);
  close(y, 0);
  close(middle.scale, Math.sqrt(a.scale * b.scale));
});

test('a hidden guide can be explicitly framed without expanding Fit all', () => {
  const size = { width: 720, height: 510 };
  const camera = frameBoxes([tilted], orientation('XY'), size);
  const travel = { ...tilted, id: 'travel', ...boxFromBounds({ x: [0, 40000], y: [-12000, 0], z: [0, 6000] }) };
  const layers = [
    boxPrimitive({ layerId: 'bounds', geometry: boxGeometry([tilted]) }),
    boxPrimitive({ layerId: 'bounds', geometry: boxGeometry([travel]), display: { visible: false } })
  ];
  const framing = new Framing();
  framing.update(camera, layers, size);
  const target = framing.focus(camera, 'bounds', ['travel']);
  assert.deepEqual(target, frameBoxes([travel], camera.rotation, size));
  assert.deepEqual(framing.frame(target), camera);
});

test('frame selection includes every footprint and falls back to the full scene if it disappears', () => {
  const other: VolumeBox = { ...tilted, id: 'b', center: [31500, -10500, 2000] };
  const second: VolumeBox = { ...tilted, center: [31020, -10500, 2000] };
  const scene = [tilted, second, other];
  const size = { width: 800, height: 600 };
  const framing = new Framing();
  const camera = frameBoxes(scene, orientation('XY'), size);
  const options = { geometry: boxGeometry(scene) };
  const layer = boxPrimitive(options);
  framing.update(camera, [layer], size);
  const focused = framing.focus(camera, layer.layerId, ['a']);
  close(focused.center[0], 31010);
  assert.ok(focused.scale > camera.scale);
  const resized = framing.update(focused, [layer], { ...size, width: 400 })!;
  close(resized.center[0], 31010);
  assert.ok(resized.scale < focused.scale);
  options.geometry = boxGeometry([other]);
  const next = framing.update(resized, [layer], size)!;
  close(next.center[0], 31500);
  options.geometry = boxGeometry(scene);
  assert.equal(framing.update(next, [layer], size), undefined);
  assert.deepEqual(framing.frame(next), camera);
});

test('switching to a custom angle refits the framed volume, including after a resize', () => {
  const size = { width: 800, height: 600 };
  const framing = new Framing();
  const other: VolumeBox = { ...tilted, id: 'b', center: [31500, -10500, 2000] };
  const layer = boxPrimitive({ geometry: boxGeometry([tilted, other]) });
  const camera = frameBoxes([tilted, other], orientation('XY'), size);
  framing.update(camera, [layer], size);
  const focused = framing.focus(camera, layer.layerId, ['a']);
  const [{ rotation }] = resolveOrientations([{ id: 'angle', label: 'Angle', eye: [0, -1, 1], up: [0, 1, 1] }]);
  assert.ok(rotation);
  const next = framing.orient(focused, rotation);
  assert.deepEqual(next, frameBoxes([tilted], rotation, size));
  const narrow = { width: 360, height: 600 };
  assert.deepEqual(framing.update(next, [layer], narrow), frameBoxes([tilted], rotation, narrow));
});

test('live edits and resize preserve a manual camera, switching scenes resets it', () => {
  const size = { width: 800, height: 600 };
  const framing = new Framing();
  const camera = frameBoxes([tilted], orientation('3D'), size);
  const layer = boxPrimitive({ geometry: boxGeometry([tilted]) });
  framing.update(camera, [layer], size, 'one');
  framing.manual();
  const adjusted = zoom(pan(camera, 10, 20), 0, 0, 2);
  const rotated = framing.orient(adjusted, orientation('YZ'));
  assert.equal(rotated.scale, adjusted.scale);
  assert.deepEqual(rotated.center, adjusted.center);
  assert.equal(framing.update(rotated, [layer], { width: 400, height: 300 }, 'one'), undefined);
  const cleared = framing.update(rotated, [], size, 'two')!;
  assert.deepEqual(framing.update(cleared, [layer], size, 'two'), frameBoxes([tilted], orientation('YZ'), size));
});

test('the nearest interactive footprint wins across layers even when IDs collide', () => {
  const geometry = boxGeometry([tilted]);
  const camera = frameBoxes([tilted], orientation('XY'), { width: 600, height: 400 });
  const far = boxPrimitive({ geometry });
  const options = {
    geometry: boxGeometry([{ ...tilted, center: [31000, -10500, 2012] }]),
    display: { visible: true, interactive: true }
  };
  const near = boxPrimitive(options);
  for (const layers of [
    [near, far],
    [far, near]
  ])
    assert.equal(firstIntersection(layers, camera, 0, 0)?.primitive, near);
  options.display.interactive = false;
  assert.equal(firstIntersection([near, far], camera, 0, 0)?.primitive, far);
  options.display.visible = false;
  options.display.interactive = true;
  assert.equal(firstIntersection([near], camera, 0, 0), undefined);
  assert.equal(firstIntersection([boxPrimitive({ geometry, display: { opacity: 0 } })], camera, 0, 0), undefined);
});

test('hit testing returns one front surface per interactive row, preserving repeated volume IDs', () => {
  const frame = {
    width: 420,
    height: 280,
    camera: { center: vec3d.create(31000, -10500, 2000), rotation: orientation('XY'), scale: 5 }
  };
  const data: VolumeBox[] = [
    tilted,
    { ...tilted, id: 'excluded', center: [31000, -10500, 2040] },
    { ...tilted, center: [31000, -10500, 2012] },
    { ...tilted, id: 'other', center: [31000, -10500, 2012] }
  ];
  const layer = boxPrimitive({
    layerId: 'images',
    geometry: boxGeometry(data),
    order: drawOrder(data, (row) => Number(row.id === 'other')),
    display: { interactive: interactionMask(data, (row) => row.id !== 'excluded') }
  });
  const hits = hitTest([layer], frame, [215, 130]);
  assert.deepEqual(
    hits.map((h) => [h.itemId, h.index, h.depth, h.position]),
    [
      ['other', 3, 16, [31001, -10498, 2016]],
      ['a', 2, 16, [31001, -10498, 2016]],
      ['a', 0, 4, [31001, -10498, 2004]]
    ]
  );
  const front = firstIntersection([layer], frame.camera, 5, -10)!;
  assert.deepEqual(toHit(frame.camera, 5, -10, front), hits[0]);
});

test('the cursor follows the front surface within a single volume and has no implicit depth on a miss', () => {
  const camera = { center: vec3d.create(...tilted.center), rotation: orientation('3D'), scale: 5 };
  const frame = { camera, width: 420, height: 300 };
  const layer = boxPrimitive({ geometry: boxGeometry([tilted]) });
  const start = cursorAt([layer], frame, [210, 150], undefined).cursor;
  const next = cursorAt([layer], frame, [216, 151], undefined).cursor;
  assert.equal(start.plane, undefined);
  assert.equal(start.hit!.itemId, next.hit!.itemId);
  assert.notDeepEqual(start.hit!.position, next.hit!.position);
  for (const sample of [start, next]) {
    const [x, y] = project(frame, sample.hit!.position);
    close(x, sample.screen[0]);
    close(y, sample.screen[1]);
    assert.deepEqual(sample.hit, hitTest([layer], frame, sample.screen)[0]);
  }
  const miss = cursorAt([layer], frame, [0, 0], undefined).cursor;
  assert.equal(miss.hit, undefined);
  assert.equal(miss.plane, undefined);
  const top = { ...frame, camera: { ...camera, rotation: orientation('XY') } };
  assert.deepEqual(cursorAt([layer], top, [0, 0], undefined).cursor.plane?.coordinates, [30958, -10470]);
  assert.deepEqual(cursorAt([layer], top, [210, 150], undefined).cursor.plane?.coordinates, [31000, -10500]);
});

test('markers respect draw order and masks above scene and background hits', () => {
  const size = { width: 500, height: 300 };
  const frame = { ...size, camera: frameBoxes([tilted], orientation('XY'), size) };
  const marker = (id: string, interactive: boolean | boolean[]) =>
    createPrimitive({
      kind: 'points',
      content: {
        layerId: id,
        display: { interactive },
        geometry: pointGeometry(
          ['a', 'b'].map((id) => ({ id, position: [31000, -10500, 1900] })),
          10
        )
      }
    });
  const volume = boxPrimitive({ layerId: 'volume', geometry: boxGeometry([tilted]) });
  const base = boxPrimitive({
    layerId: 'base',
    geometry: boxGeometry([{ ...tilted, center: [31000, -10500, 2100] }]),
    display: { placement: 'background' }
  });
  const layers = [marker('markers', true), base, marker('stage', [true, false]), volume, marker('hidden', false)];
  const hits = hitTest(layers, frame, [250, 150]);
  assert.deepEqual(
    hits.map((h) => [h.layerId, h.index]),
    [
      ['stage', 0],
      ['markers', 1],
      ['markers', 0],
      ['volume', 0],
      ['base', 0]
    ]
  );
  const front = firstIntersection(layers, frame.camera, 0, 0)!;
  assert.deepEqual(toHit(frame.camera, 0, 0, front), hits[0]);
});

test('an interactive background yields to every visible scene hit regardless of depth and order', () => {
  const camera = frameBoxes([tilted], orientation('XY'), { width: 600, height: 400 });
  const backdrop = boxPrimitive({
    geometry: boxGeometry([{ ...tilted, center: [31000, -10500, 2900] }]),
    display: { placement: 'background' }
  });
  const volume = boxPrimitive({ geometry: boxGeometry([tilted]) });
  assert.equal(firstIntersection([backdrop], camera, 0, 0)?.primitive, backdrop);
  for (const layers of [
    [backdrop, volume],
    [volume, backdrop]
  ]) {
    assert.equal(firstIntersection(layers, camera, 0, 0)?.primitive, volume);
  }
});

test('picking resolves coplanar ties like the renderer, within and across layers', () => {
  const camera = frameBoxes([tilted], orientation('3D'), { width: 640, height: 480 });
  const other = { ...tilted, id: 'b' };
  const data = [tilted, other];
  const shared = boxPrimitive({
    geometry: boxGeometry(data),
    order: drawOrder(data, (item) => Number(item.id === 'b'))
  });
  assert.equal(firstIntersection([shared], camera, 0, 0)?.id, 'b');
  const first = boxPrimitive({ geometry: boxGeometry([tilted]) });
  const second = boxPrimitive({ geometry: boxGeometry([other]) });
  assert.equal(firstIntersection([first, second], camera, 0, 0)?.id, 'a');
  assert.equal(firstIntersection([second, first], camera, 0, 0)?.id, 'b');
  const closer = boxPrimitive({ geometry: boxGeometry([{ ...tilted, center: [31000, -10500, 2000.1] }]) });
  assert.equal(firstIntersection([second, closer], camera, 0, 0)?.id, 'a');
});

test('fit all includes visible context, frame selection scopes repeated IDs to each layer', () => {
  const size = { width: 640, height: 480 };
  const other: VolumeBox = { ...tilted, id: 'b', center: [31030, -10500, 2000] };
  const options = {
    layerId: 'plan',
    geometry: boxGeometry([{ ...tilted, center: [31500, -10500, 2000] }]),
    display: { visible: true, interactive: false }
  };
  const plan = boxPrimitive(options);
  const acquired = boxPrimitive({ layerId: 'acquired', geometry: boxGeometry([tilted, other]) });
  const framing = new Framing();
  const layers = [plan, acquired];
  const camera = frameBoxes([], orientation('XY'), size);
  const all = framing.update(camera, layers, size)!;
  close(all.center[0], 31250);
  const focused = framing.focus(all, acquired.layerId, ['a', 'b']);
  close(focused.center[0], 31015);
  options.display.visible = false;
  assert.deepEqual(framing.frame(all), focused);
});

test('initial, layer and item framing combine visible primitives within one layer', () => {
  const size = { width: 640, height: 480 };
  const rotation = orientation('XY');
  const start = frameBoxes([], rotation, size);
  const layerId = 'regions';
  const box = boxPrimitive({ layerId, geometry: boxGeometry([tilted]) });
  const display = { opacity: 1 };
  const points = createPrimitive({
    kind: 'points',
    content: {
      layerId,
      display,
      geometry: pointGeometry(
        [
          { id: tilted.id, position: [31111, -10500, 2000] },
          { id: 'b', position: [31311, -10500, 2000] }
        ],
        8
      )
    }
  });
  const unrelated = boxPrimitive({
    layerId: 'volumes',
    geometry: boxGeometry([{ ...tilted, center: [0, 0, 0] }])
  });
  const framing = new Framing();
  const primitives = [unrelated, box, points];
  const opened = framing.update(start, primitives, size, 'plan', [layerId])!;
  // The left edge of the box is at 30989. The farthest visible point is at 31311.
  close(opened.center[0], 31150);
  assert.deepEqual(framing.focus(start, layerId), opened);
  const item = framing.focus(start, layerId, [tilted.id]);
  close(item.center[0], 31050);
  close(framing.focus(start, layerId, ['b']).center[0], 31311);
  display.opacity = 0;
  assert.deepEqual(framing.focus(start, layerId), frameBoxes([tilted], rotation, size));
  display.opacity = 1;
  const saved = framing.snapshot(opened, 'XY')!;
  const restored = new Framing();
  restored.restore(saved.sceneId, saved.framing);
  assert.deepEqual(restored.update(start, [points, unrelated, box], size, 'plan'), opened);
});

test('a compound hit keeps the layer ID and the source row of each primitive', () => {
  const size = { width: 500, height: 300 };
  const camera = frameBoxes([tilted], orientation('XY'), size);
  const layerId = 'regions';
  const box = boxPrimitive({ layerId, geometry: boxGeometry([tilted]) });
  const points = createPrimitive({
    kind: 'points',
    content: {
      layerId,
      display: {},
      geometry: pointGeometry(
        [
          { id: 'other', position: [0, 0, 0] },
          { id: tilted.id, position: tilted.center }
        ],
        8
      )
    }
  });
  const scene = [box, points];
  const hits = hitTest(scene, { ...size, camera }, [250, 150]);
  assert.deepEqual(
    hits.map(({ layerId, itemId, index }) => [layerId, itemId, index]),
    [
      ['regions', 'a', 1],
      ['regions', 'a', 0]
    ]
  );
  assert.equal(firstIntersection(scene, camera, 0, 0)?.primitive, points);
});

test('a new scene loaded while all layers are hidden is framed for the first reveal', () => {
  const size = { width: 640, height: 480 };
  const framing = new Framing();
  const old = frameBoxes([], orientation('XY'), size);
  const geometry = boxGeometry([tilted]);
  const layer = boxPrimitive({ geometry, display: { visible: false } });
  const camera = framing.update(old, [layer], size, 'hidden');
  assert.deepEqual(camera, frameBoxes([tilted], old.rotation, size));
});

test('a stale leave cannot clear a newer viewer or list highlight', () => {
  let id: string | undefined;
  const events = primitiveEvents(
    () => [tilted],
    () => ({}),
    { get: () => id, set: (value) => (id = value) }
  );
  const hit = { layerId: 'planned', itemId: 'a', index: 0, depth: 4, position: tilted.center };
  const pointer = new Event('pointermove') as PointerEvent;
  const leaveXY = events.enter(pointer, hit);
  const leaveXZ = events.enter(pointer, hit);
  leaveXY();
  assert.equal(id, 'a');
  leaveXZ();
  assert.equal(id, undefined);
  const leave = events.enter(pointer, hit);
  id = 'from-list';
  leave();
  assert.equal(id, 'from-list');
});

test('marker priority matches paint order without changing the source index', () => {
  const points = [
    { id: 'first', position: [0, 0, 0] as const },
    { id: 'last', position: [0, 0, 0] as const }
  ];
  const camera = frameScene(undefined, orientation('XY'), { width: 500, height: 300 });
  const content = {
    geometry: pointGeometry(points, 8),
    display: {},
    styles: [{ size: 10 }, { size: 4 }],
    order: drawOrder(points, (_, i) => -i, true)
  };
  const layer = createPrimitive({ kind: 'points', content });
  assert.equal(firstIntersection([layer], camera, 0, 0)?.index, 0);
  assert.equal(markers(content, { width: 500, height: 300, camera })[10], 5);
});

test('highlighting a coincident object leaves the original hit target unchanged', () => {
  const camera = frameBoxes([tilted], orientation('XY'), { width: 500, height: 300 });
  const layer = boxPrimitive({
    layerId: 'planned',
    geometry: boxGeometry([tilted, { ...tilted, id: 'b' }]),
    highlights: new Map([[1, { fillOpacity: 1, strokeOpacity: 1, width: 2 }]])
  });
  const frame = { width: 500, height: 300, camera };
  const [hit] = hitTest([layer], frame, [250, 150]);
  assert.deepEqual(hit, { layerId: 'planned', itemId: 'a', index: 0, depth: 4, position: [31000, -10500, 2004] });
  assert.deepEqual(hitTest([layer], frame, [0, 0]), []);
});

test('a marker is sized in CSS pixels, and fits by centering without changing zoom', () => {
  const content = {
    layerId: 'stage',
    display: { marker: 'crosshair' as const, size: 18 },
    geometry: pointGeometry([{ id: 'p', position: [100, 20, 3] }], 18)
  };
  const layer = createPrimitive({ kind: 'points', content });
  const viewport = { width: 500, height: 300 };
  const start = frameBoxes([], orientation('XY'), viewport);
  const framing = new Framing();
  const camera = framing.update(start, [layer], viewport)!;
  assert.deepEqual([...camera.center], [100, 20, 3]);
  assert.equal(camera.scale, start.scale);
  for (const scale of [1, 30]) {
    const frame = { ...viewport, camera: { ...camera, scale } };
    assert.deepEqual(markers(content, frame).subarray(0, 3), new Float32Array([250, 150, 9]));
    const hit = firstIntersection([layer], frame.camera, 7, 0);
    assert.deepEqual(toHit(frame.camera, 7, 0, hit!).position, [100, 20, 3]);
    assert.equal(firstIntersection([layer], frame.camera, 11, 0), undefined);
  }
  content.geometry = pointGeometry([{ id: 'p', position: [50, 20, 3] }], 18);
  assert.equal(framing.update(camera, [layer], viewport), undefined);
  close(framing.focus(camera, 'stage').center[0], 50);
});

test('a pick on an empty canvas projects onto the editing plane unless it is edge-on', () => {
  const plane = {
    center: [12, 30, -10],
    edges: [
      [10, 0, 5],
      [0, 6, 0]
    ]
  } as const;
  const viewport = { width: 400, height: 350 };
  const camera = orbit(frameBoxes([tilted], orientation('XY'), viewport), 0.48, 0.15);
  const result = intersectPlane({ ...viewport, camera }, project({ ...viewport, camera }, [14, 31, -9]), plane);
  assert.ok(result);
  close(result[0], 14);
  close(result[1], 31);
  close(result[2], -9);
  assert.equal(
    intersectPlane({ ...viewport, camera: { ...camera, rotation: orientation('XZ') } }, [42, 31], plane),
    undefined
  );
});
