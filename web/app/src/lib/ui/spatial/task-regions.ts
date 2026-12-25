import type { LineSet, Scene, Segment, Vec3 } from '@voxel/viewer';

import type { SpecimenAxis } from '../../models/instrument/config.ts';
import { tiledAxes, type Region } from '../../models/instrument/plan.ts';

export interface Point {
  x: number;
  y: number;
}

/** The convex hull, counterclockwise (Andrew's monotone chain). */
function hull(points: Point[]): Point[] {
  const sorted = [...points].sort((a, b) => a.x - b.x || a.y - b.y);
  if (sorted.length < 3) return sorted;
  const cross = (o: Point, a: Point, b: Point) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower: Point[] = [];
  for (const point of sorted) {
    while (lower.length >= 2 && cross(lower.at(-2)!, lower.at(-1)!, point) <= 0) lower.pop();
    lower.push(point);
  }
  const upper: Point[] = [];
  for (const point of sorted.toReversed()) {
    while (upper.length >= 2 && cross(upper.at(-2)!, upper.at(-1)!, point) <= 0) upper.pop();
    upper.push(point);
  }
  return [...lower.slice(0, -1), ...upper.slice(0, -1)];
}

/** The operator's requested outline, independent of tile coverage or camera calibration. */
export function taskRegion({ outline, bounds }: Region, scan: SpecimenAxis) {
  const [a, b] = tiledAxes(scan);
  const points: Point[] = [];
  for (const point of outline.points) {
    const x = point[a],
      y = point[b];
    if (x === undefined || y === undefined) return;
    points.push({ x, y });
  }
  if (!points.length) return;
  const xs = points.map((point) => point.x);
  const ys = points.map((point) => point.y);
  const extent = { minX: Math.min(...xs), minY: Math.min(...ys), maxX: Math.max(...xs), maxY: Math.max(...ys) };

  const at = ({ x, y }: Point, depth: number): Vec3 =>
    scan === 'x' ? [depth, x, y] : scan === 'y' ? [x, depth, y] : [x, y, depth];
  const span = (point: Point): Segment => [at(point, bounds[0]), at(point, bounds[1])];
  if (outline.kind === 'explicit_points') {
    const segments = points.map(span);
    // Each position stands alone. Attach the label to the first one in view.
    return { points, ring: [], extent, at, segments, position: segments.map((segment) => ({ segments: [segment] })) };
  }

  let ring: Point[];
  if (outline.kind === 'bounding_box') {
    const { minX, minY, maxX, maxY } = extent;
    const low = { x: minX, y: minY },
      high = { x: maxX, y: maxY };
    if (minX === maxX && minY === maxY) ring = [low];
    else if (minX === maxX || minY === maxY) ring = [low, high];
    else ring = [low, { x: maxX, y: minY }, high, { x: minX, y: maxY }];
  } else {
    ring = hull(points);
  }

  const segments = ring.map(span);
  // Join both ends of each scan. A collinear hull has just one edge on each face.
  const edges = ring.length < 3 ? ring.length - 1 : ring.length;
  for (let i = 0; i < edges; i++) {
    const from = segments[i],
      to = segments[(i + 1) % ring.length];
    segments.push([from[0], to[0]], [from[1], to[1]]);
  }
  const position: LineSet = { segments };
  return { points, ring, extent, at, segments, position };
}

export type TaskShape = NonNullable<ReturnType<typeof taskRegion>>;
type Side = -1 | 0 | 1;
export type RegionHandle =
  | { kind: 'label' }
  | { kind: 'box'; x: Side; y: Side }
  | { kind: 'point'; index: number }
  | { kind: 'edge'; from: number; to: number }
  | { kind: 'scan'; end: 0 | 1 };

/** Always measure from pointer-down. A change of modifiers or hull membership must not
 * move the fixed corner or change which input points the operator grabbed. */
export function editRegion(
  region: Region,
  scan: SpecimenAxis,
  shape: TaskShape,
  handle: RegionHandle,
  delta: Point,
  { altKey, shiftKey }: Pick<MouseEvent, 'altKey' | 'shiftKey'>
): Region | undefined {
  if (handle.kind === 'scan') {
    if (!delta.x) return region;
    const bounds: [number, number] = [...region.bounds];
    bounds[handle.end] += delta.x;
    if (altKey) bounds[1 - handle.end] -= delta.x;
    if (bounds[0] >= bounds[1]) return;
    return { ...region, bounds };
  }

  const { points, extent } = shape;
  const [a, b] = tiledAxes(scan);
  let moved: Point[];
  if (handle.kind === 'box') {
    const { minX, maxX, minY, maxY } = extent;
    const width = maxX - minX,
      height = maxY - minY;
    // A box drawn from a single stage position can grow in either direction.
    const x = !width && handle.x ? Math.sign(delta.x) : handle.x;
    const y = !height && handle.y ? Math.sign(delta.y) : handle.y;
    let dw = x * delta.x,
      dh = y * delta.y;
    if (shiftKey && x && y && width && height) {
      const ratio = (dw * width + dh * height) / (width ** 2 + height ** 2);
      dw = ratio * width;
      dh = ratio * height;
    }
    const factor = altKey ? 2 : 1;
    dw = Math.max(-width / factor, dw);
    dh = Math.max(-height / factor, dh);
    moved = [
      { x: minX - (x < 0 || altKey ? dw : 0), y: minY - (y < 0 || altKey ? dh : 0) },
      { x: maxX + (x > 0 || altKey ? dw : 0), y: maxY + (y > 0 || altKey ? dh : 0) }
    ];
    if (moved[0].x === minX && moved[0].y === minY && moved[1].x === maxX && moved[1].y === maxY) return region;
  } else {
    let { x, y } = delta;
    if (handle.kind === 'edge') {
      const p = points[handle.from],
        q = points[handle.to];
      const nx = p.y - q.y,
        ny = q.x - p.x;
      const length2 = nx * nx + ny * ny;
      if (!length2) return;
      const factor = (nx * x + ny * y) / length2;
      x = nx * factor;
      y = ny * factor;
    }
    if (!x && !y) return region;
    moved = points.map((p, i) => {
      if (handle.kind === 'point' && handle.index !== i) return p;
      if (handle.kind === 'edge' && handle.from !== i && handle.to !== i) return p;
      return { x: p.x + x, y: p.y + y };
    });
    if (region.outline.kind !== 'bounding_box' && new Set(moved.map((p) => p.x + ',' + p.y)).size !== moved.length)
      return;
  }
  return {
    ...region,
    outline: { kind: region.outline.kind, points: moved.map(({ x, y }) => ({ [a]: x, [b]: y })) }
  };
}

export type Pixel = readonly [number, number];
export interface Grip {
  key: string;
  name: string;
  at: Pixel;
  handle: RegionHandle;
  inner?: boolean;
  length?: number;
  angle?: number;
}

// A projected physical axis also accounts for reversed faces and camera roll.
export function axisDirection(viewer: Pick<Scene.ViewerContext, 'project'>, axis: SpecimenAxis): Pixel {
  const [x, y] = viewer.project([0, 0, 0]);
  const [u, v] = viewer.project([axis === 'x' ? 1000 : 0, axis === 'y' ? 1000 : 0, axis === 'z' ? 1000 : 0]);
  const length = Math.hypot(u - x, v - y);
  return [(u - x) / length, (v - y) / length];
}

const corners = [
  [-1, -1],
  [1, -1],
  [1, 1],
  [-1, 1]
] as const;

type Projection = Pick<Scene.ViewerContext, 'project' | 'pose' | 'plane'>;

/** Place handles on the visible face. Keep the stagger based on the saved scan span during a resize. */
export function projectGrips(
  viewer: Projection,
  task: TaskShape & { region: Region },
  scan: SpecimenAxis,
  bounds = task.region.bounds
): Grip[] {
  if (!viewer.plane) return [];
  const { points, ring, extent, at } = task;
  const { minX, maxX, minY, maxY } = extent;
  const box = task.region.outline.kind === 'bounding_box';
  const ordered = task.region.outline.kind === 'explicit_points';
  if (viewer.plane.includes(scan.toUpperCase())) {
    // Both ends belong to the whole task, even for a list of discrete captures.
    const mid = ordered ? points[0] : { x: (minX + maxX) / 2, y: (minY + maxY) / 2 };
    const [u, v] = axisDirection(viewer, scan);
    // A thin scan can project to less than one pixel. Stagger the grips
    // along the face so both ends can be grabbed at any zoom.
    const depthPixels = (task.region.bounds[1] - task.region.bounds[0]) * viewer.pose.scale;
    const spread = depthPixels < 12 ? 11 : 0;
    return ([0, 1] as const).map((end) => {
      const [x, y] = viewer.project(at(mid, bounds[end]));
      const shift = end ? spread : -spread;
      return {
        key: 'scan' + end,
        name: (end ? 'End' : 'Start') + ' of ' + scan.toUpperCase() + ' scan',
        at: [x - v * shift, y + u * shift],
        angle: Math.atan2(v, u) + Math.PI / 2,
        handle: { kind: 'scan', end }
      };
    });
  }
  const project = (p: Point) => viewer.project(at(p, bounds[0]));
  const result: Grip[] = [];
  const indices = new Map(ring.length && !box ? points.map((p, i) => [p, i] as const) : []);
  const hull = new Set(ring);
  const vertices = box ? corners.map(([x, y]) => ({ x: x < 0 ? minX : maxX, y: y < 0 ? minY : maxY })) : ring;
  const count = vertices.length === 2 ? 1 : vertices.length;
  for (let i = 0; i < count; i++) {
    const j = (i + 1) % vertices.length;
    const p = vertices[i],
      q = vertices[j];
    const [x, y] = project(p),
      [u, v] = project(q);
    const length = Math.hypot(u - x, v - y);
    if (length < 18) continue;
    const handle: RegionHandle = box
      ? {
          kind: 'box',
          x: corners[i][0] === corners[j][0] ? corners[i][0] : 0,
          y: corners[i][1] === corners[j][1] ? corners[i][1] : 0
        }
      : { kind: 'edge', from: indices.get(p)!, to: indices.get(q)! };
    result.push({
      key: 'edge' + i,
      name: 'Move edge ' + (i + 1),
      handle,
      at: [(x + u) / 2, (y + v) / 2],
      length,
      angle: Math.atan2(v - y, u - x)
    });
  }
  if (box) {
    corners.forEach(([x, y], i) => {
      if ((minX === maxX && x === -1) || (minY === maxY && y === -1)) return;
      result.push({
        key: 'corner' + i,
        name: 'Resize corner ' + (i + 1),
        at: project(vertices[i]),
        handle: { kind: 'box', x, y }
      });
    });
  } else {
    points.forEach((p, i) =>
      result.push({
        key: 'point' + i,
        name: 'Move point ' + (i + 1),
        at: project(p),
        inner: !ordered && !hull.has(p),
        handle: { kind: 'point', index: i }
      })
    );
  }
  return result;
}

// Suppress crowded numbers without testing every point against every other point.
export function pointNumbers(grips: readonly Grip[], label?: Scene.LabelBounds) {
  const shown = new Set<string>();
  const occupied = new Set<string>();
  const cell = (x: number, y: number) => Math.round(x / 16) + ',' + Math.round(y / 16);
  for (const {
    at: [x, y]
  } of grips)
    occupied.add(cell(x, y));
  for (const {
    key,
    at: [x, y]
  } of grips) {
    const place = cell(x + 16, y + 16);
    if (occupied.has(place)) continue;
    if (label && x + 16 >= label.left && x + 16 <= label.right && y + 16 >= label.top && y + 16 <= label.bottom)
      continue;
    shown.add(key);
    occupied.add(place);
  }
  return shown;
}
