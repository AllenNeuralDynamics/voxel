import { quatd, vec3d, type Quatd } from 'wgpu-matrix';

import { project, type Bounds } from '../../camera/camera.ts';
import { boxCorners, type BoxItem, type RGB } from '../../geometry.ts';
import type { Geometry, RenderFrame } from '../../layer.ts';
import { boxHits } from './picking.ts';
export { boxCorners, boxFromBounds } from '../../geometry.ts';

/** A missing color inherits the viewer's foreground at draw time. */
export type VolumeBox = BoxItem & { readonly label: string };

/** Two backgrounds can coincide in one projection but have different depths.
 * Draw the first visible outline once, without merging their 3D geometry. */
export function projectedBoxes<T extends VolumeBox>(boxes: readonly T[], frame: RenderFrame) {
  const { rectangles } = frame;
  if (!rectangles) return boxes;
  const visible = boxes.filter((box) => {
    if (!box.edges.every((edge) => edge.filter((n) => n !== 0).length <= 1)) return true;
    const corners = boxCorners(box);
    const [x1, y1] = project(frame, corners[0]);
    const [x2, y2] = project(frame, corners[7]);
    const rect = [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)];
    if (rectangles.some((other) => rect.every((value, i) => Math.abs(value - other[i]) < 0.5))) return false;
    rectangles.push(rect);
    return true;
  });
  return visible.length === boxes.length ? boxes : visible;
}

/** Copy once per input change, never per frame. Reading each coordinate also
 * tracks reactive edits made by a Svelte host inside an existing array. */
export function snapshot(boxes: readonly BoxItem[], defaultColor?: RGB): readonly IndexedBox[] {
  return boxes.map(({ id, label = id, center, edges: [a, b, c], color = defaultColor }, index) => ({
    index,
    id,
    label,
    center: [...center],
    edges: [[...a], [...b], [...c]],
    color: color && [...color]
  }));
}

/** The support of a parallelepiped on each camera axis gives exact projected bounds. */
export function bounds(boxes: readonly VolumeBox[], rotation: Quatd): Bounds | undefined {
  if (!boxes.length) return undefined;
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  for (const box of boxes) {
    const center = vec3d.transformQuat(box.center, rotation);
    const [a, b, c] = box.edges.map((edge) => vec3d.transformQuat(edge, rotation));
    for (let j = 0; j < 3; j++) {
      const r = (Math.abs(a[j]) + Math.abs(b[j]) + Math.abs(c[j])) / 2;
      lo[j] = Math.min(lo[j], center[j] - r);
      hi[j] = Math.max(hi[j], center[j] + r);
    }
  }
  return { lo, hi };
}

export type IndexedBox = VolumeBox & { readonly index: number };

export type BoxGeometry = Geometry<IndexedBox>;

export function boxGeometry(input: readonly BoxItem[], color?: RGB): BoxGeometry {
  const data = snapshot(input, color);
  return {
    data,
    labels: new Map(data.map((box) => [box.id, box.label])),
    world: bounds(data, quatd.identity()),
    bounds: (rotation, ids) => bounds(ids ? data.filter((box) => ids.has(box.id)) : data, rotation),
    hits: (camera, x, y, mask) => boxHits(data, camera, x, y, mask)
  };
}
