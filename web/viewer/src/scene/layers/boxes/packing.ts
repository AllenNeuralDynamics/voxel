import { vec3d } from 'wgpu-matrix';

import type { Content } from '../../layer.ts';
import { boxCorners, type IndexedBox, type VolumeBox } from './geometry.ts';
import type { BoxContent, BoxStyle } from './layer.ts';

// Match Box, Paint and Display in boxes.wgsl.
const FLOATS_PER_BOX = 11 * 4;
export const PAINT_FLOATS = 12;
export const DISPLAY_FLOATS = 4;

// A negative RGB defers the color choice to the shader so changing the background
// never rewrites the instance paint buffer.
const inherited = [-1, -1, -1] as const;

export function packStyle(style: BoxStyle, data = new Float32Array(PAINT_FLOATS), start = 0) {
  data.set(style.fill ?? inherited, start);
  data[start + 3] = style.fillOpacity;
  data.set(style.stroke ?? inherited, start + 4);
  data[start + 7] = style.strokeOpacity;
  data[start + 8] = style.width;
  data[start + 9] = style.dash?.[0] ?? 0;
  data[start + 10] = style.dash?.[1] ?? 0;
  data[start + 11] = Number(!!style.planarOnly);
  return data;
}

export function packStyles(boxes: readonly IndexedBox[], styles: NonNullable<BoxContent['styles']>) {
  const data = new Float32Array(PAINT_FLOATS * boxes.length);
  boxes.forEach(({ index }, i) => packStyle(styles.items[index], data, PAINT_FLOATS * i));
  return data;
}

/** A solid fill wins equal depth by drawing first. Blended outlines and backgrounds win by drawing last. */
export function packOrder(boxes: readonly IndexedBox[], order?: Content['order']) {
  const data = new Uint32Array(2 * boxes.length);
  for (let i = 0; i < boxes.length; i++) {
    const index = order?.indices[i] ?? boxes[i].index;
    data[i * 2] = index;
    data[(boxes.length - i) * 2 - 1] = index;
  }
  return data;
}

export function packBoxes(boxes: readonly VolumeBox[], origin: readonly number[] = boxes[0]?.center ?? [0, 0, 0]) {
  const data = new Float32Array(FLOATS_PER_BOX * Math.max(1, boxes.length));
  boxes.forEach((box, i) => {
    const start = i * FLOATS_PER_BOX;
    // Form corners before rounding. At a travel limit, adding a large half-span
    // to a rounded center would lose the small distance to the camera.
    boxCorners(box).forEach((corner, j) => data.set(vec3d.subtract(corner, origin), start + 4 * j));
    const center = vec3d.subtract(box.center, origin);
    box.edges.forEach((edge, j) => {
      // Signed plane equations keep adjacent faces coplanar even for reversed scans.
      const normal = vec3d.normalize(vec3d.cross(box.edges[(j + 1) % 3], box.edges[(j + 2) % 3]));
      if (vec3d.dot(normal, edge) < 0) vec3d.negate(normal, normal);
      const distance = vec3d.dot(normal, center);
      const half = vec3d.dot(normal, edge) / 2;
      data[start + 3 + 4 * j] = distance - half;
      data.set(normal, start + 32 + 4 * j);
      data[start + 35 + 4 * j] = distance + half;
    });
  });
  return { origin, data };
}
