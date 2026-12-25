import { quatd, vec3d } from 'wgpu-matrix';

import { project, type Camera } from '../camera/camera.ts';
import type { PointItem, RGB, Vec3 } from '../geometry.ts';
import { foreground, type RenderFrame, type PrimitiveDisplay, type Content, type Geometry } from '../layer.ts';

export interface PointStyle extends PrimitiveDisplay {
  marker?: 'crosshair' | 'circle';
  size?: number;
  color?: RGB;
}

export interface PointContent extends Content {
  geometry: Geometry<PointItem>;
  display: PointStyle;
  highlights?: ReadonlyMap<number, PointStyle>;
  styles?: readonly PointStyle[];
}

export function pointBounds(data: readonly PointItem[], rotation: Camera['rotation'], ids?: ReadonlySet<string>) {
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  for (const { id, position } of data) {
    if (ids && !ids.has(id)) continue;
    const p = vec3d.transformQuat(position, rotation);
    for (let i = 0; i < 3; i++) {
      lo[i] = Math.min(lo[i], p[i]);
      hi[i] = Math.max(hi[i], p[i]);
    }
  }
  return lo[0] === Infinity ? undefined : { lo, hi };
}

export function pointGeometry(
  input: readonly PointItem[],
  size: number | ((index: number) => number)
): PointContent['geometry'] {
  const data = input.map(({ position, ...item }) => ({ ...item, position: [...position] as Vec3 }));
  const bounds: PointContent['geometry']['bounds'] = (rotation, ids) => pointBounds(data, rotation, ids);
  return {
    data,
    labels: new Map(data.map(({ id, label }) => [id, label ?? id])),
    bounds,
    world: bounds(quatd.identity()),
    *hits(camera, x, y, mask) {
      // Screen markers draw in input order over the scene.
      for (let i = data.length - 1; i >= 0; i--) {
        if (mask && !mask[i]) continue;
        const { id, position } = data[i];
        const radius = Math.max(4, (typeof size === 'number' ? size : size(i)) / 2);
        const p = vec3d.transformQuat(vec3d.subtract(position, camera.center), camera.rotation);
        if (Math.hypot(x - p[0] * camera.scale, y + p[1] * camera.scale) <= radius)
          yield { id, index: i, depth: p[2], position };
      }
    }
  };
}

/** Project once per viewer so marker size stays constant in CSS pixels. */
export function markers(content: PointContent, frame: RenderFrame) {
  const { opacity = 1 } = content.display;
  const ink = foreground(frame);
  const data = new Float32Array(8 * content.geometry.data.length);
  content.geometry.data.forEach((_, i) => {
    const index = content.order?.indices[i] ?? i;
    const { position, color } = content.geometry.data[index];
    const {
      size = 8,
      marker,
      color: rgb = color ?? ink
    } = content.highlights?.get(index) ?? content.styles?.[index] ?? content.display;
    const [x, y] = project(frame, position);
    const r = Math.max(1, size / 2);
    data.set([x, y, r, marker === 'crosshair' ? 1.5 : 0, ...rgb], i * 8);
    data[i * 8 + 7] = opacity;
  });
  return data;
}

export function drawMarkers(ctx: CanvasRenderingContext2D, data: Float32Array) {
  for (let i = 0; i < data.length; i += 8) {
    const [x, y, r, stroke, red, green, blue, opacity] = data.subarray(i, i + 8);
    ctx.fillStyle = ctx.strokeStyle = 'rgb(' + [red, green, blue].map((x) => x * 255).join(' ') + ')';
    ctx.globalAlpha = opacity;
    ctx.beginPath();
    if (stroke) {
      ctx.lineWidth = stroke;
      ctx.moveTo(x - r, y);
      ctx.lineTo(x + r, y);
      ctx.moveTo(x, y - r);
      ctx.lineTo(x, y + r);
      ctx.stroke();
    } else {
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}
