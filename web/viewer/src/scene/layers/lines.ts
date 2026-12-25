import { quatd, vec3d, type Quatd } from 'wgpu-matrix';

import { project } from '../camera/camera.ts';
import type { Item, LineGeometry, LineItem, LineSet, PointItem, RGB, Segment, Vec3 } from '../geometry.ts';
import { foreground, type Content, type Geometry, type RenderFrame } from '../layer.ts';
import type { Stroke } from './boxes/layer';
import { pointBounds } from './points.ts';

export interface LineMarker {
  shape: 'arrow';
  /** Fraction of physical length, from 0 at the start to 1 at the end. */
  at: number;
  /** Arrow length in CSS pixels. Defaults to 6. */
  size?: number;
  color?: RGB;
}

interface LineStyle extends Stroke {
  markers?: readonly LineMarker[] | false;
}

interface Path extends LineSet {
  /** Cumulative world distances at connected vertices. Independent segments have no shared length. */
  distances?: number[];
}

interface PreparedLine extends Item {
  path(rotation: Quatd): Path;
}

export interface LineContent extends Content {
  geometry: Geometry<PreparedLine>;
  highlights?: ReadonlyMap<number, LineStyle | false>;
  styles: readonly (LineStyle | false)[];
}

function prepare(shape: LineGeometry): Path {
  if ('segments' in shape) return shape;
  const { points, closed } = shape;
  const segments: Segment[] = [];
  const distances = [0];
  const count = closed ? points.length : points.length - 1;
  for (let i = 0; i < count; i++) {
    const a = points[i],
      b = points[(i + 1) % points.length];
    const length = vec3d.distance(a, b);
    if (!length) continue;
    segments.push([a, b]);
    distances.push(distances[distances.length - 1] + length);
  }
  return { segments, distances };
}

export function lineGeometry(input: readonly LineItem[], width: (index: number) => number): Geometry<PreparedLine> {
  const points: PointItem[] = [];
  const data = input.map((item): PreparedLine => {
    const { id, label } = item;
    function snapshot(point: Vec3): Vec3 {
      const position: Vec3 = [...point];
      points.push({ id, position });
      return position;
    }
    if ('resolve' in item) {
      // Pan and zoom preserve rotation. Each viewer can reuse its own outline for drawing and picking.
      for (const position of item.points) points.push({ id, position });
      const cache = new WeakMap<Quatd, Path>();
      return {
        id,
        label,
        path(rotation) {
          let path = cache.get(rotation);
          if (!path) {
            path = prepare(item.resolve(rotation));
            cache.set(rotation, path);
          }
          return path;
        }
      };
    }
    const path =
      'segments' in item
        ? { segments: item.segments.map(([a, b]): Segment => [snapshot(a), snapshot(b)]) }
        : prepare({ points: item.points.map(snapshot), closed: item.closed });
    return { id, label, path: () => path };
  });
  return {
    data,
    labels: new Map(data.map(({ id, label }) => [id, label ?? id])),
    world: pointBounds(points, quatd.identity()),
    bounds: (rotation, ids) => pointBounds(points, rotation, ids),
    *hits(camera, x, y, mask) {
      const view = (point: Vec3) => vec3d.transformQuat(vec3d.subtract(point, camera.center), camera.rotation);
      for (let index = data.length - 1; index >= 0; index--) {
        if (mask && !mask[index]) continue;
        const { id } = data[index];
        const stroke = width(index);
        if (stroke <= 0) continue;
        let distance = Math.max(4, stroke / 2);
        let position: Vec3 | undefined;
        for (const [a, b] of data[index].path(camera.rotation).segments) {
          const start = view(a);
          const end = view(b);
          const dx = end[0] - start[0],
            dy = end[1] - start[1];
          const u = x / camera.scale - start[0],
            v = -y / camera.scale - start[1];
          const length2 = dx * dx + dy * dy;
          const t = length2 ? Math.max(0, Math.min(1, (u * dx + v * dy) / length2)) : Number(end[2] > start[2]);
          const d = Math.hypot(u - t * dx, v - t * dy) * camera.scale;
          if (d > distance) continue;
          distance = d;
          const p = vec3d.lerp(a, b, t);
          position = [p[0], p[1], p[2]];
        }
        if (position) yield { id, index, position, depth: view(position)[2] };
      }
    }
  };
}

type Pixel = readonly [number, number];
interface Edge {
  start: Pixel;
  end: Pixel;
  width: number;
  color: RGB;
  opacity: number;
  dash?: Stroke['dash'];
  arrow?: boolean;
}

/** Convert the fraction of a whole path into a fraction of this segment.
 * At an interior vertex the outgoing segment supplies the direction. */
function markerOffset(at: number, segment: number, distances?: number[]) {
  if (!(at >= 0 && at <= 1)) return;
  if (!distances) return at;
  const last = distances.length - 1;
  const distance = at * distances[last];
  const from = distances[segment],
    to = distances[segment + 1];
  if (distance < from || (distance >= to && segment + 1 < last)) return;
  return (distance - from) / (to - from);
}

/** Keep the center attached to a physical point and orient the arrow in the screen plane. */
function arrow(start: Pixel, end: Pixel, at: number, size: number, color: RGB, opacity: number): Edge {
  const dx = end[0] - start[0],
    dy = end[1] - start[1];
  const x = start[0] + at * dx,
    y = start[1] + at * dy;
  const half = size / (2 * Math.hypot(dx, dy));
  return {
    start: [x - dx * half, y - dy * half],
    end: [x + dx * half, y + dy * half],
    width: size,
    color,
    opacity,
    arrow: true
  };
}

/** A face-on wireframe has coincident front and back edges. Draw each once, including
 * on reverse views. An isolated segment seen end-on still marks its position. */
export function screenLines(content: LineContent, frame: RenderFrame) {
  const ink = foreground(frame);
  const result: Edge[] = [];
  const key = ([x, y]: Pixel) => Math.round(x * 1000) + ',' + Math.round(y * 1000);
  content.geometry.data.forEach((_, i) => {
    const index = content.order?.indices[i] ?? i;
    const style = content.highlights?.get(index) ?? content.styles[index];
    if (!style) return;
    const opacity = (content.display?.opacity ?? 1) * (style.opacity ?? 1);
    const width = style.width ?? 1;
    if (width <= 0 || opacity <= 0) return;
    const color = style.color ?? ink;
    const seen = new Set<string>();
    const ends = new Map<string, Pixel>();
    const { segments, distances } = content.geometry.data[index].path(frame.camera.rotation);
    const arrows: Edge[] = [];
    let projectedLength = 0;
    for (const [segment, [a, b]] of segments.entries()) {
      const start = project(frame, a),
        end = project(frame, b);
      const u = key(start),
        v = key(end);
      if (u === v) {
        if (!seen.has(u)) ends.set(u, start);
        continue;
      }
      // A shared stroke can have two directions. Collapse repeat passes only in the same direction.
      const direction = u + ';' + v;
      const repeated = seen.has(direction);
      if (style.markers && (distances || !repeated)) {
        const span = Math.hypot(end[0] - start[0], end[1] - start[1]);
        projectedLength += span;
        for (const marker of style.markers) {
          const size = marker.size ?? 6;
          const at = markerOffset(marker.at, segment, distances);
          if (at === undefined || !(size > 0) || (!distances && span < 3 * size)) continue;
          arrows.push(arrow(start, end, at, size, marker.color ?? color, opacity));
        }
      }
      if (repeated) continue;
      seen.add(direction);
      if (seen.has(v + ';' + u)) continue;
      seen.add(u);
      seen.add(v);
      ends.delete(u);
      ends.delete(v);
      result.push({ start, end, width, color, opacity, dash: style.dash });
    }
    for (const start of ends.values()) result.push({ start, end: start, width: Math.max(5, width), color, opacity });
    for (const marker of arrows) if (!distances || projectedLength >= 3 * marker.width) result.push(marker);
  });
  return result;
}

export function drawLines(ctx: CanvasRenderingContext2D, lines: Edge[]) {
  ctx.lineCap = 'square';
  for (const { start, end, width, color, opacity, dash, arrow } of lines) {
    ctx.strokeStyle = ctx.fillStyle = 'rgb(' + color.map((c) => 255 * c).join(' ') + ')';
    ctx.globalAlpha = opacity;
    ctx.beginPath();
    if (arrow) {
      const nx = (start[1] - end[1]) / 2;
      const ny = (end[0] - start[0]) / 2;
      ctx.moveTo(start[0] + nx, start[1] + ny);
      ctx.lineTo(...end);
      ctx.lineTo(start[0] - nx, start[1] - ny);
      ctx.fill();
    } else if (start === end) {
      ctx.arc(...start, width / 2, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.setLineDash(dash ? [...dash] : []);
      ctx.lineWidth = width;
      ctx.moveTo(...start);
      ctx.lineTo(...end);
      ctx.stroke();
    }
  }
}
