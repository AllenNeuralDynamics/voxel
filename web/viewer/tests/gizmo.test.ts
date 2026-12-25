import assert from 'node:assert/strict';
import { test } from 'node:test';

import { armLength, axisTips, cubeBounds, cubeFaces, hubSize } from '../src/controls/gizmo/geometry.ts';
import { planeAxes } from '../src/live/overlay/gizmo.ts';
import { orientation, orbit } from '../src/scene/camera/camera.ts';
import { allOrientations, resolveOrientations } from '../src/scene/camera/orientations.ts';
import { gizmoAxes } from '../src/scene/overlay/gizmo.ts';
import { frameScene } from '../src/scene/scene.ts';

test('Scene and a camera with the same right and down directions show the same faces and axes', () => {
  const x = { x: 1, y: 0, z: 0 };
  const y = { x: 0, y: 1, z: 0 };
  const downY = { x: 0, y: -1, z: 0 };
  const downZ = { x: 0, y: 0, z: -1 };
  for (const [plane, reverse, right, down] of [
    ['XY', false, x, downY],
    ['XY', true, x, y],
    ['XZ', false, x, downZ],
    ['YZ', false, y, downZ]
  ] as const) {
    const live = planeAxes({ right, down });
    const scene = gizmoAxes(orientation(plane, reverse));
    assert.deepEqual(
      cubeFaces(live).map((side) => side.face),
      cubeFaces(scene).map((side) => side.face)
    );
    for (const [i, axis] of live.entries()) {
      assert.ok(Math.abs(axis.x - scene[i].x) < 1e-10);
      assert.ok(Math.abs(axis.y - scene[i].y) < 1e-10);
    }
  }
});

test('cube bounds touch the outermost corners in face-on and oblique views', () => {
  const camera = frameScene(undefined, orientation('XY'), { width: 400, height: 400 });
  for (const dx of [0, 0.15, Math.PI / 4, Math.PI / 2, 2.3]) {
    for (const dy of [0, -0.7, 1.2, Math.PI]) {
      const axes = gizmoAxes(orbit(camera, dx, dy).rotation);
      const { width, height } = cubeBounds(axes);
      const corners = cubeFaces(axes).flatMap((face) => face.corners);
      for (const [i, size] of [width, height].entries()) {
        const values = corners.map((point) => point[i]);
        assert.ok(Math.abs(Math.min(...values) + size / 2) < 1e-8);
        assert.ok(Math.abs(Math.max(...values) - size / 2) < 1e-8);
      }
    }
  }
});

test('the gizmo keeps the projected arm lengths when tips are clear', () => {
  for (const view of ['XY', 'XZ', 'YZ', '3D'] as const) {
    const tips = axisTips(gizmoAxes(orientation(view)));
    assert.equal(tips.length, view === '3D' ? 3 : 2);
    for (const { axis, x, y } of tips) {
      assert.ok(Math.abs(x - armLength * axis.x) < 1e-8);
      assert.ok(Math.abs(y - armLength * axis.y) < 1e-8);
    }
  }
});

test('coincident detector tips stay distinct without reversing a positive axis or its cube face', () => {
  const axes = planeAxes({ right: { x: 1, y: 0, z: 0 }, down: { x: 0, y: Math.SQRT1_2, z: Math.SQRT1_2 } });
  const tips = axisTips(axes);
  assert.ok(tips[1].y > 0 && tips[2].y > 0);
  assert.ok(Math.abs(tips[1].y - tips[2].y) > 6);
  assert.deepEqual(
    cubeFaces(axes).map(({ face }) => face),
    ['+Y', '-Z']
  );
  assert.equal(axes[2].y, Math.SQRT1_2);
});

test('same and opposite tips stay separately clickable in oblique Scene and Live views', () => {
  const camera = frameScene(undefined, orientation('XY'), { width: 400, height: 400 });
  for (const sign of [-1, 1]) {
    const live = planeAxes({ right: { x: Math.SQRT1_2, y: sign * Math.SQRT1_2, z: 0 }, down: { x: 0, y: 0, z: 1 } });
    const scenes = [-0.09, 0, 0.09].map((tilt) => gizmoAxes(orbit(camera, (sign * Math.PI) / 4, tilt).rotation));
    for (const axes of [live, ...scenes]) {
      const tips = axisTips(axes);
      assert.equal(tips.length, 3);
      for (const tip of tips) {
        assert.ok(Math.hypot(tip.x, tip.y) <= armLength + 1e-8);
        assert.ok(Math.abs(tip.axis.x * tip.y - tip.axis.y * tip.x) < 1e-8);
        for (const other of tips) {
          if (other === tip) continue;
          const same = Math.hypot(tip.x - other.x, tip.y - other.y);
          const opposite = Math.hypot(tip.x + other.x, tip.y + other.y);
          const gap = Math.min(same, opposite);
          assert.ok(gap > 6);
          assert.ok(gap >= tip.hitRadius + other.hitRadius);
        }
      }
    }
  }
});

test('the center cube presents the same signed faces at the same angle as the standalone cube', () => {
  const axes = gizmoAxes(orientation('3D'));
  const full = cubeFaces(axes);
  const hub = cubeFaces(axes, hubSize);
  assert.equal(hub.length, 3);
  for (const [i, face] of hub.entries()) {
    assert.equal(face.face, full[i].face);
    assert.ok(Math.abs(face.x * full[i].y - face.y * full[i].x) < 1e-8);
    assert.ok(face.x * full[i].x + face.y * full[i].y > 0);
    assert.ok(Math.hypot(face.x, face.y) < Math.hypot(full[i].x, full[i].y));
  }
});

test('a downward Y detector shows the reverse side of XY in Live', () => {
  const axes = planeAxes({ right: { x: 1, y: 0, z: 0 }, down: { x: 0, y: 1, z: 0 } });
  const [face] = cubeFaces(axes);
  assert.equal(face.face, '-Z');
  assert.equal(face.reverse, true);
});

test('an oblique Live plane sees Right and Back even though both normals are positive', () => {
  const axes = planeAxes({ right: { x: Math.SQRT1_2, y: -Math.SQRT1_2, z: 0 }, down: { x: 0, y: 0, z: 1 } });
  const [x, y] = cubeFaces(axes);
  assert.equal(x.face, '+X');
  assert.equal(y.face, '+Y');
  assert.equal(x.reverse, false);
  assert.equal(y.reverse, true);
});

test('the cube shading follows all six named stage views through a small orbit', () => {
  for (const view of allOrientations(resolveOrientations(['XY', 'XZ', 'YZ']))) {
    const axes = gizmoAxes(view.rotation!);
    const faces = cubeFaces(axes);
    const reverse = ['Bottom', 'Back', 'Left'].includes(view.label);
    assert.equal(faces.length, 1);
    assert.equal(faces[0].face, view.face);
    assert.equal(faces[0].reverse, reverse);
    const camera = frameScene(undefined, view.rotation!, { width: 400, height: 400 });
    const tilted = cubeFaces(gizmoAxes(orbit(camera, 0.12, -0.24).rotation));
    const visible = tilted.find((f) => f.axis.plane === view.plane);
    assert.equal(visible?.face, view.face);
    assert.equal(visible?.reverse, reverse);
  }
});
