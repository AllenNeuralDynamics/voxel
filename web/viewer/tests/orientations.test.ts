import assert from 'node:assert/strict';
import { test } from 'node:test';

import { quatd, vec3d } from 'wgpu-matrix';

import { orientation, stagePlane, project, pan, zoom } from '../src/scene/camera/camera.ts';
import {
  customOrientation,
  allOrientations,
  orientationRows,
  planeCoordinates,
  referenceGrid,
  defaultOrientations,
  findOrientation,
  poseOrientation,
  resolveOrientations,
  sameRotation,
  type CustomOrientation
} from '../src/scene/camera/orientations.ts';

const oblique: CustomOrientation = { id: 'oblique', label: 'Front oblique', eye: [0, -2, 2], up: [0, 0, 3] };

test('custom orientations look down the eye direction with the projected up vector pointing up', () => {
  const [{ rotation }] = resolveOrientations([oblique]);
  assert.ok(rotation);
  const eye = vec3d.transformQuat(vec3d.normalize(oblique.eye), rotation);
  const up = vec3d.transformQuat(oblique.up, rotation);
  assert.ok(vec3d.distance(eye, [0, 0, 1]) < 1e-10);
  assert.ok(Math.abs(up[0]) < 1e-10 && up[1] > 0);
  const [equivalent] = resolveOrientations([{ ...oblique, eye: [0, -1, 1], up: [0, 1, 1] }]);
  assert.ok(sameRotation(rotation, equivalent.rotation!));
});

test('only configured orientations and shortcuts are available, in the supplied order', () => {
  const choices = resolveOrientations([oblique, 'XZ']);
  assert.deepEqual(
    choices.map((v) => v.id),
    ['oblique', 'XZ']
  );
  assert.deepEqual(
    choices.map((v) => v.shortcut),
    ['7', '2']
  );
  assert.equal(findOrientation(choices, 'XY'), undefined);
  assert.equal(findOrientation(choices, '3D'), undefined);
  const fixed = resolveOrientations(['XY']);
  assert.equal(fixed[0].shortcut, undefined);
  assert.equal(fixed[0].reverse?.shortcut, undefined);
  assert.ok(sameRotation(fixed[0].rotation!, orientation('XY')));
});

test('an application can replace the overview angle and retain the overview shortcut', () => {
  const defaults = resolveOrientations(defaultOrientations);
  assert.equal(defaults[0].id, 'overview');
  assert.ok(sameRotation(defaults[0].rotation!, orientation('3D')));
  const custom = resolveOrientations([{ ...oblique, id: 'overview' }, 'XY']);
  assert.equal(findOrientation(custom, 'overview'), custom[0]);
  assert.equal(findOrientation(custom, '3D'), undefined);
  assert.equal(custom[0].shortcut, '0');
  assert.ok(!sameRotation(custom[0].rotation!, defaults[0].rotation!));
});

test('pose restoration respects the available camera tools', () => {
  const fixed = resolveOrientations(['XY', oblique]);
  const opposite = fixed[1].rotation!.map((x) => -x);
  assert.equal(poseOrientation(fixed, fixed[0], opposite), fixed[1]);
  assert.throws(() => poseOrientation(fixed, fixed[0], orientation('YZ')), /available orientation/);
  const custom = poseOrientation(fixed, fixed[0], orientation('YZ'), true);
  assert.equal(custom, customOrientation);
  assert.equal(poseOrientation(fixed, custom, opposite, true), fixed[1]);
});

test('stage orientations address all six sides and survive pose restoration', () => {
  const choices = resolveOrientations(['XY', 'XZ', 'YZ']);
  const faces = [...allOrientations(choices)];
  assert.deepEqual(
    faces.map((v) => v.face),
    ['+Z', '-Z', '-Y', '+Y', '+X', '-X']
  );
  for (const preset of faces) {
    const rotation = preset.rotation!;
    const normal = vec3d.transformQuat([0, 0, 1], quatd.inverse(rotation));
    const axis = 'XYZ'.indexOf(preset.face![1]);
    assert.ok(Math.abs(normal[axis] - (preset.face![0] === '+' ? 1 : -1)) < 1e-10);
    assert.equal(stagePlane(rotation), ['YZ', 'XZ', 'XY'][axis]);
    assert.equal(findOrientation(choices, preset.id), preset);
    assert.equal(poseOrientation(choices, customOrientation, rotation), preset);
    assert.equal(referenceGrid(choices, preset, rotation)?.angle, 0);
  }
});

test('a stage point keeps its physical coordinates from either side and under screen roll', () => {
  const choices = resolveOrientations(['XY', 'XZ', 'YZ']);
  const point = [305, -291, 1001] as const;
  for (const preset of allOrientations(choices)) {
    const rotation = quatd.multiply(quatd.fromAxisAngle([0, 0, 1], 0.6), preset.rotation!);
    const camera = { center: vec3d.create(300, -290, 1000), scale: 2, rotation };
    const [x, y] = project({ camera, width: 600, height: 300 }, point);
    const result = planeCoordinates(camera, x - 300, y - 150, undefined)!;
    assert.equal(result.axes.join(''), preset.plane);
    result.axes.forEach((axis, index) => {
      assert.ok(Math.abs(result.coordinates[index] - point['XYZ'.indexOf(axis)]) < 1e-9);
    });
  }
});

test('a detector sharing the underside of XY appears once and keeps its saved identity', () => {
  const detector: CustomOrientation = {
    id: 'image',
    label: 'Image plane',
    eye: [0, 0, -1],
    up: [0, -1, 0],
    origin: [0, 0, 0]
  };
  const choices = resolveOrientations([detector, 'XY']);
  const rows = orientationRows(choices);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].preset.face, '+Z');
  const bottom = rows[1].preset;
  assert.equal(bottom.face, '-Z');
  assert.equal(rows[1].alias, choices[0]);
  assert.equal(bottom.shortcut, '4');
  assert.equal(choices[0].shortcut, undefined);
  assert.equal(poseOrientation(choices, bottom, choices[0].rotation!), bottom);
  assert.equal(poseOrientation(choices, choices[0], bottom.rotation!), choices[0]);
  assert.equal(orientationRows(resolveOrientations([{ ...detector, up: [1, 0, 0] }, 'XY'])).length, 3);
  assert.equal(orientationRows(resolveOrientations([{ ...detector, origin: [20, 0, 0] }, 'XY'])).length, 3);
});

test('custom orientations keep their order and remain available when the digit shortcuts run out', () => {
  const presets = [1, 2, 3, 4].map((n) => ({ ...oblique, id: 'scan' + n, eye: [0, -n, 2] as const }));
  const rows = orientationRows(resolveOrientations([...presets, 'XZ'])).filter(({ preset }) => !preset.plane);
  assert.deepEqual(
    rows.map(({ preset }) => preset.id),
    presets.map(({ id }) => id)
  );
  assert.deepEqual(
    rows.map(({ preset }) => preset.shortcut),
    ['7', '8', '9', undefined]
  );
});

test('a tilted reference stays calibrated during pan and zoom, and vanishes off-plane', () => {
  const origin = [125, -60, 200] as const;
  const choices = resolveOrientations(['overview', { ...oblique, origin }]);
  const [overview, preset] = choices;
  const rotation = preset.rotation!;
  const grid = referenceGrid(choices, preset, rotation)!;
  assert.equal(grid.angle, 0);
  assert.equal(stagePlane(rotation), undefined);
  const start = { center: vec3d.create(...origin), scale: 0.5, rotation };
  const camera = pan(zoom(start, 0, 0, 4), 15, -25);
  const frame = { camera, width: 600, height: 400 };
  const point = vec3d.add(grid.origin, vec3d.scale(vec3d.normalize([0, 1, 1]), 50));
  const [x, y] = project(frame, point);
  assert.ok(Math.abs(x - 315) < 1e-9 && Math.abs(y - 75) < 1e-9);
  assert.equal(referenceGrid(choices, overview, overview.rotation!), undefined);
  assert.equal(referenceGrid(choices, preset, overview.rotation!), undefined);
  assert.equal(referenceGrid(choices, customOrientation, overview.rotation!), undefined);
  const rolled = quatd.multiply(quatd.fromAxisAngle([0, 0, 1], 0.25), rotation);
  assert.ok(Math.abs(referenceGrid(choices, customOrientation, rolled)!.angle + 0.25) < 1e-9);
});

test('oblique coordinates follow the reference origin and axes through pan, zoom, roll and reversal', () => {
  const origin = [125, -60, 200] as const;
  const choices = resolveOrientations([{ ...oblique, origin }]);
  const rotation = choices[0].rotation!;
  const point = vec3d.add(origin, vec3d.transformQuat([40, -30, 81], quatd.inverse(rotation)));
  for (const angle of [0, Math.PI]) {
    const turn = quatd.fromEuler(0, angle, 0.3, 'xyz');
    const start = { center: vec3d.create(...origin), scale: 0.5, rotation: quatd.multiply(turn, rotation) };
    const camera = pan(zoom(start, 0, 0, 4), 15, -25);
    const reference = referenceGrid(choices, customOrientation, camera.rotation);
    const [x, y] = project({ camera, width: 600, height: 400 }, point);
    const result = planeCoordinates(camera, x - 300, y - 200, reference)!;
    assert.deepEqual(result.axes, ['U', 'V']);
    assert.ok(Math.abs(result.coordinates[0] - 40) < 1e-9);
    assert.ok(Math.abs(result.coordinates[1] + 30) < 1e-9);
  }
});

test('ambiguous IDs and invalid camera directions fail before drawing', () => {
  assert.throws(() => resolveOrientations(['XY', { ...oblique, id: 'XY-reverse' }]), /Duplicate/);
  assert.throws(() => resolveOrientations([{ ...oblique, origin: [NaN, 0, 0] }]), /origin/);
  assert.throws(() => resolveOrientations([]), /at least one/);
  assert.throws(() => resolveOrientations(['XY', { ...oblique, id: 'XY' }]), /Duplicate/);
  assert.throws(() => resolveOrientations([{ ...oblique, id: 'custom' }]), /Invalid/);
  assert.throws(() => resolveOrientations([{ ...oblique, label: '  ' }]), /Invalid/);
  assert.throws(() => resolveOrientations([{ ...oblique, eye: [0, 0, 0] }]), /nonzero/);
  assert.throws(() => resolveOrientations([{ ...oblique, up: [NaN, 1, 0] }]), /finite/);
  assert.throws(() => resolveOrientations([{ ...oblique, up: [0, 1, -1] }]), /parallel/);
});
