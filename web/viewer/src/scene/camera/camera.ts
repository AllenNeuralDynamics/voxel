import { mat4d, quatd, vec3d, type Quatd, type Vec3d } from 'wgpu-matrix';

import { stageAxes, type Plane } from '../../axes.ts';
import type { Rect, Vec3 } from '../geometry.ts';

export { faceOf, stageAxes, type Plane, type Face } from '../../axes.ts';

export interface Camera {
  center: Vec3d;
  rotation: Quatd;
  /** CSS pixels per micrometre, independent of display pixel ratio. */
  scale: number;
}

function viewNormal(rotation: Quatd) {
  return vec3d.transformQuat([0, 0, 1], quatd.inverse(rotation));
}

/** The stage plane facing the camera most directly, independent of roll and side. */
export function nearestPlane(rotation: Quatd): Plane {
  const normal = viewNormal(rotation);
  let nearest = 0;
  for (let i = 1; i < stageAxes.length; i++) {
    if (Math.abs(normal[i]) > Math.abs(normal[nearest])) nearest = i;
  }
  return stageAxes[nearest].plane;
}

// The specimen tint and coincident-boundary pass depend on the projection, even
// when a detector preset and a stage face have different names or screen roll.
export function stagePlane(rotation: Quatd): Plane | undefined {
  const normal = viewNormal(rotation);
  return stageAxes.find((_, i) => Math.abs(normal[i]) > 1 - 1e-12)?.plane;
}

export function orientation(view: Plane | '3D', reverse = false): Quatd {
  if (view === '3D') return quatd.fromMat(mat4d.lookAt([0.8, -1.35, 1], [0, 0, 0], [0, 0, 1]));
  const axis = stageAxes.find((axis) => axis.plane === view)!;
  const eye = axis.positive !== reverse ? axis.vector : vec3d.negate(axis.vector);
  // Keep X to the right for top and bottom, and Z up on the four vertical faces.
  const up = view === 'XY' ? [0, reverse ? -1 : 1, 0] : [0, 0, 1];
  return quatd.fromMat(mat4d.lookAt(eye, [0, 0, 0], up));
}

export interface Viewport {
  width: number;
  height: number;
}

export interface Frame extends Viewport {
  camera: Camera;
  /** A stage-aligned projection, independent of grid visibility. */
  planar?: boolean;
}

/** Canvas coordinates in CSS pixels, with the origin at the top left. */
export function project({ camera, width, height }: Frame, point: readonly number[] | Vec3d) {
  const [x, y] = vec3d.transformQuat(vec3d.subtract(point, camera.center), camera.rotation);
  return [width / 2 + x * camera.scale, height / 2 - y * camera.scale] as const;
}

/** Orthographic pick in camera-relative CSS pixels at a known view depth. */
export function unproject(camera: Camera, x: number, y: number, depth: number): Vec3 {
  const offset = vec3d.transformQuat([x / camera.scale, -y / camera.scale, depth], quatd.inverse(camera.rotation));
  const [a, b, c] = vec3d.add(camera.center, offset);
  return [a, b, c];
}

/** Intersect the ray through a canvas pixel with the infinite plane of a rectangle.
 * A collapsed or edge-on plane cannot determine a unique position. */
export function intersectPlane(
  { camera, width, height }: Frame,
  [x, y]: readonly [number, number],
  plane: Rect
): Vec3 | undefined {
  const normal = vec3d.cross(plane.edges[0], plane.edges[1]);
  const [nx, ny, nz] = vec3d.transformQuat(normal, camera.rotation);
  if (Math.abs(nz) <= 1e-10 * vec3d.length(normal)) return;
  const dx = x - width / 2;
  const dy = y - height / 2;
  const distance = vec3d.dot(normal, vec3d.subtract(plane.center, camera.center));
  const depth = (distance - (nx * dx - ny * dy) / camera.scale) / nz;
  return unproject(camera, dx, dy, depth);
}

/** Bounds measured along the axes of the requested view. */
export interface Bounds {
  lo: number[];
  hi: number[];
}

export function fit(bounds: Bounds | undefined, rotation: Quatd, { width, height }: Viewport): Camera {
  if (!bounds) return { center: vec3d.create(), rotation, scale: 1 };
  const { lo, hi } = bounds;
  const center = vec3d.transformQuat(vec3d.lerp(lo, hi, 0.5), quatd.inverse(rotation));
  const scale = Math.min(
    Math.max(1, width) / Math.max(hi[0] - lo[0], 0.001),
    Math.max(1, height) / Math.max(hi[1] - lo[1], 0.001)
  );
  return { center, rotation, scale };
}

export function orbit(camera: Camera, dx: number, dy: number): Camera {
  const turn = quatd.fromEuler(dy, dx, 0, 'xyz');
  return { ...camera, rotation: quatd.normalize(quatd.multiply(turn, camera.rotation)) };
}

export function pan(camera: Camera, dx: number, dy: number): Camera {
  const delta = vec3d.transformQuat([-dx / camera.scale, dy / camera.scale, 0], quatd.inverse(camera.rotation));
  return { ...camera, center: vec3d.add(camera.center, delta) };
}

/** x and y are offsets from the canvas center in CSS pixels. */
export function zoom(camera: Camera, x: number, y: number, factor: number): Camera {
  const scale = Math.min(1e6, Math.max(1e-7, camera.scale * factor));
  const shift = 1 - scale / camera.scale;
  return pan({ ...camera, scale }, x * shift, y * shift);
}

/** A portable snapshot. Rotation is a world-to-view quaternion in XYZW order. */
export interface CameraPose {
  center: readonly [number, number, number];
  rotation: readonly [number, number, number, number];
  scale: number;
}

export function cameraPose(camera: Camera): CameraPose {
  const [x, y, z] = camera.center;
  const [i, j, k, w] = camera.rotation;
  return { center: [x, y, z], rotation: [i, j, k, w], scale: camera.scale };
}

export function restoreCamera({ center, rotation, scale }: CameraPose): Camera {
  const length = Math.hypot(...rotation);
  if (!center.every(Number.isFinite) || !Number.isFinite(length) || !length || !Number.isFinite(scale) || scale <= 0)
    throw new RangeError('Invalid camera pose');
  return { center: vec3d.create(...center), rotation: quatd.normalize(quatd.create(...rotation)), scale };
}
