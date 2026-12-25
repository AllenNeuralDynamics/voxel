import { vec3d, type Vec3d } from 'wgpu-matrix';

import type { Camera } from '../../camera/camera.ts';
import type { VolumeBox } from './geometry.ts';

const LINE_TOLERANCE = 3; // CSS pixels

/** A single frame has four collapsed side faces. Test the actual boundary
 * segments so the nearest one wins when the detector is seen edge-on. */
function edgeDepth(edge: Vec3d, across: Vec3d, x: number, y: number, scale: number) {
  const [dx, dy, dz] = edge;
  const length2 = dx * dx + dy * dy;
  const area = Math.abs(dx * across[1] - dy * across[0]);
  if (!length2 || area * scale >= Math.sqrt(length2)) return -Infinity;
  const t = Math.max(-0.5, Math.min(0.5, (x * dx + y * dy) / length2));
  return Math.hypot(x - t * dx, y - t * dy) * scale <= LINE_TOLERANCE ? t * dz : -Infinity;
}

/** Intersect a ray with one face in camera space, without inverting the image transform. */
function faceDepth(u: Vec3d, v: Vec3d, across: Vec3d, x: number, y: number, scale: number) {
  const det = u[0] * v[1] - u[1] * v[0];
  if (Math.abs(det) < 1e-12) {
    if (vec3d.lengthSq(u) === 0) return edgeDepth(v, across, x, y, scale);
    if (vec3d.lengthSq(v) === 0) return edgeDepth(u, across, x, y, scale);
    return -Infinity;
  }
  const a = (x * v[1] - y * v[0]) / det;
  const b = (y * u[0] - x * u[1]) / det;
  return Math.abs(a) <= 0.5 && Math.abs(b) <= 0.5 ? a * u[2] + b * v[2] : -Infinity;
}

/** Report the foremost face of each intersected box, including flat detector frames. */
export function* boxHits(boxes: readonly VolumeBox[], camera: Camera, x: number, y: number, mask?: readonly boolean[]) {
  for (let index = 0; index < boxes.length; index++) {
    if (mask && !mask[index]) continue;
    const box = boxes[index];
    let depth = -Infinity;
    const p = vec3d.transformQuat(vec3d.subtract(box.center, camera.center), camera.rotation);
    const edges = box.edges.map((e) => vec3d.transformQuat(e, camera.rotation));
    for (let i = 0; i < 3; i++) {
      const across = edges[i];
      const u = edges[(i + 1) % 3];
      const v = edges[(i + 2) % 3];
      for (const side of [-0.5, 0.5]) {
        const dx = x / camera.scale - p[0] - side * across[0];
        const dy = -y / camera.scale - p[1] - side * across[1];
        const z = p[2] + side * across[2] + faceDepth(u, v, across, dx, dy, camera.scale);
        depth = Math.max(depth, z);
      }
    }
    if (Number.isFinite(depth)) yield { id: box.id, index, depth };
  }
}
