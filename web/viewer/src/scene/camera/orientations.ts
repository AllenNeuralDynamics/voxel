import { mat4d, quatd, vec3d, type Quatd } from 'wgpu-matrix';

import type { Vec3 } from '../geometry.ts';
import { faceOf, orientation, stageAxes, stagePlane, unproject, type Camera, type Face, type Plane } from './camera.ts';

/** Both directions are in world space. Eye points from the subject toward the camera. */
export interface CustomOrientation {
  readonly id: string;
  readonly label: string;
  readonly eye: Vec3;
  readonly up: Vec3;
  /** A physical reference plane through this point, normal to eye, with up as its vertical axis. */
  readonly origin?: Vec3;
}

export type Orientation = 'overview' | Plane | CustomOrientation;
export const defaultOrientations: readonly Orientation[] = ['overview', 'XY', 'XZ', 'YZ'];

export interface NamedOrientation {
  id: string;
  label: string;
  /** Absent for a custom camera pose between presets. */
  rotation?: Quatd;
  /** A stage plane supplies a pair of opposing camera orientations. */
  plane?: Plane;
  face?: Face;
  reverse?: NamedOrientation;
  origin?: Vec3;
  shortcut?: string;
}

/** A description of the current pose, never a preset or a tool. */
export const customOrientation: NamedOrientation = { id: 'custom', label: 'Custom' };

const planes = {
  XY: { label: 'Top', opposite: 'Bottom', shortcut: '1', reverseShortcut: '4' },
  XZ: { label: 'Front', opposite: 'Back', shortcut: '2', reverseShortcut: '5' },
  YZ: { label: 'Right', opposite: 'Left', shortcut: '3', reverseShortcut: '6' }
};

function stageOrientation(plane: Plane): NamedOrientation {
  const axis = stageAxes.find((axis) => axis.plane === plane)!;
  const { label, opposite, shortcut, reverseShortcut } = planes[plane];
  const origin: Vec3 = [0, 0, 0];
  return {
    id: plane,
    plane,
    origin,
    shortcut,
    label,
    face: faceOf(axis, axis.positive),
    rotation: orientation(plane),
    reverse: {
      id: plane + '-reverse',
      plane,
      origin,
      label: opposite,
      shortcut: reverseShortcut,
      face: faceOf(axis, !axis.positive),
      rotation: orientation(plane, true)
    }
  };
}

function direction(vector: Vec3, id: string) {
  const length = Math.hypot(...vector);
  if (!Number.isFinite(length) || length === 0)
    throw new RangeError('Expected a finite, nonzero direction for preset ' + id);
  return vec3d.divScalar(vector, length);
}

function resolveOrientation(preset: Orientation): NamedOrientation {
  if (preset === 'overview') return { id: preset, label: 'Overview', rotation: orientation('3D'), shortcut: '0' };
  if (typeof preset === 'string') {
    if (!Object.hasOwn(planes, preset)) throw new RangeError('Unknown viewer preset ' + preset);
    return stageOrientation(preset);
  }
  const { id, label, origin } = preset;
  if (origin && (origin.length !== 3 || !origin.every(Number.isFinite)))
    throw new RangeError('Invalid reference origin for preset ' + id);
  if (!id.trim() || !label.trim() || id === customOrientation.id)
    throw new RangeError('Invalid custom orientation ' + id);
  const eye = direction(preset.eye, id);
  const up = direction(preset.up, id);
  if (vec3d.length(vec3d.cross(eye, up)) < 1e-6)
    throw new RangeError('Eye and up must not be parallel for preset ' + id);
  const rotation = quatd.fromMat(mat4d.lookAt(eye, [0, 0, 0], up));
  return { id, label, rotation, origin, shortcut: id === 'overview' ? '0' : undefined };
}

/** Preserve application order, including the first preset as the initial orientation. */
export function resolveOrientations(options: readonly Orientation[]) {
  if (!options.length) throw new RangeError('Viewer needs at least one preset');
  const choices = options.map(resolveOrientation);
  const ids = new Set<string>();
  for (const choice of allOrientations(choices)) {
    if (ids.has(choice.id)) throw new RangeError('Duplicate orientation ID ' + choice.id);
    ids.add(choice.id);
    if (choices.length === 1) choice.shortcut = undefined;
  }
  // Allocate the remaining digits only to presets with their own menu row.
  if (choices.length > 1) {
    let next = 7;
    for (const { preset } of orientationRows(choices)) {
      if (!preset.shortcut && next <= 9) preset.shortcut = String(next++);
    }
  }
  return choices;
}

export function* allOrientations(choices: readonly NamedOrientation[]) {
  for (const preset of choices) {
    yield preset;
    if (preset.reverse) yield preset.reverse;
  }
}

export function findOrientation(choices: readonly NamedOrientation[], id?: string) {
  if (!id) return;
  for (const preset of allOrientations(choices)) if (preset.id === id) return preset;
}

export function sameRotation(a: Quatd, b: Quatd) {
  // Unit quaternions q and -q describe the same orientation.
  return Math.abs(quatd.dot(a, b)) > 1 - 1e-10;
}

// Merge only genuinely interchangeable orientations. Two parallel detector frames may
// differ in roll or origin, in which case switching still changes the picture.
function equivalent(a: NamedOrientation, b: NamedOrientation) {
  return (
    !!a.rotation &&
    !!b.rotation &&
    !!a.origin &&
    !!b.origin &&
    vec3d.equals(a.origin, b.origin) &&
    sameRotation(a.rotation, b.rotation)
  );
}

export function orientationRows(choices: readonly NamedOrientation[]) {
  const all = [...allOrientations(choices)];
  const fixed = all.filter((preset) => preset.plane || preset.id === 'overview');
  fixed.sort((a, b) => Number(a.shortcut ?? 0) - Number(b.shortcut ?? 0));
  const aliases = new Map<NamedOrientation, NamedOrientation>();
  const custom: NamedOrientation[] = [];
  for (const preset of choices) {
    if (preset.plane || preset.id === 'overview') continue;
    const match = fixed.find((face) => face.plane && equivalent(preset, face));
    if (match && !aliases.has(match)) aliases.set(match, preset);
    else custom.push(preset);
  }
  return [...fixed, ...custom].map((preset, index) => ({
    preset,
    alias: aliases.get(preset),
    separate: index === fixed.length && index > 0
  }));
}

// A free camera can look straight at either side of a plane, with arbitrary roll.
// Keep the grid tied to the reference axes, even when rotated on the screen.
export function referenceGrid(choices: readonly NamedOrientation[], active: NamedOrientation, rotation: Quatd) {
  if (active.rotation) {
    if (active.origin && sameRotation(active.rotation, rotation))
      return { origin: active.origin, rotation: active.rotation, angle: 0 };
    return;
  }
  for (const preset of choices) {
    if (!preset.origin || !preset.rotation) continue;
    const relative = quatd.multiply(rotation, quatd.inverse(preset.rotation));
    const [nx, ny] = vec3d.transformQuat([0, 0, 1], relative);
    if (Math.hypot(nx, ny) > 1e-6) continue;
    const [x, y] = vec3d.transformQuat([1, 0, 0], relative);
    return { origin: preset.origin, rotation: preset.rotation, angle: Math.atan2(-y, x) };
  }
}

/** Camera-relative pixels to physical coordinates. Only the two in-plane components
 * are independent of depth, even when viewed from behind or with screen roll. */
export function planeCoordinates(camera: Camera, x: number, y: number, reference: ReturnType<typeof referenceGrid>) {
  const plane = stagePlane(camera.rotation);
  if (!plane && !reference) return;
  const point = unproject(camera, x, y, 0);
  if (plane === 'XY') return { axes: ['X', 'Y'], coordinates: [point[0], point[1]] } as const;
  if (plane === 'XZ') return { axes: ['X', 'Z'], coordinates: [point[0], point[2]] } as const;
  if (plane === 'YZ') return { axes: ['Y', 'Z'], coordinates: [point[1], point[2]] } as const;
  if (reference) {
    const [u, v] = vec3d.transformQuat(vec3d.subtract(point, reference.origin), reference.rotation);
    return { axes: ['U', 'V'], coordinates: [u, v] } as const;
  }
}

/** Restoring a pose must never introduce an orientation excluded by the host. */
export function poseOrientation(
  choices: readonly NamedOrientation[],
  active: NamedOrientation,
  rotation: Quatd,
  canOrbit = false
) {
  if (active.rotation && sameRotation(active.rotation, rotation)) return active;
  for (const preset of allOrientations(choices)) {
    if (preset.rotation && sameRotation(preset.rotation, rotation)) return preset;
  }
  if (canOrbit) return customOrientation;
  throw new RangeError('Camera pose does not match an available orientation');
}
