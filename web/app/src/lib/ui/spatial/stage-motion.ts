import type { Rect, RectItem, Scene, Vec3 } from '@voxel/viewer';
import { imageRect, type ImagingPlane } from '@voxel/viewer/geometry';

import type { StagePosition } from '../../api/feed/frames.ts';
import { SPECIMEN_AXES, type Span, type SpecimenAxis } from '../../models/instrument/config.ts';
import { tiledAxes } from '../../models/instrument/plan.ts';
import type { Stage } from '../../models/instrument/stage.svelte';

/** Calibrated detector rectangles with the stage at zero, including any crop offset. */
export function cameraRectangles(planes: readonly ImagingPlane[]): RectItem[] {
  return planes.flatMap((plane) =>
    Object.entries(plane.pictures).map(([id, picture]) => ({ id, ...imageRect(plane, picture) }))
  );
}

export function footprintsAt(cameras: readonly RectItem[], [x, y, z]: Vec3, prefix = '') {
  return cameras.map(({ id, center, edges }): RectItem => ({
    id: prefix + id,
    center: [center[0] + x, center[1] + y, center[2] + z],
    edges
  }));
}

/** Only requested axes have a destination. The other axes follow the live stage. */
export function stageMove(position: Vec3, { x, y, z }: Partial<StagePosition>, footprints: readonly RectItem[]) {
  if (x === undefined && y === undefined && z === undefined) return;
  const target: Vec3 = [x ?? position[0], y ?? position[1], z ?? position[2]];
  const [dx, dy, dz] = target.map((value, i) => value - position[i]);
  return { target, footprints: footprintsAt(footprints, [dx, dy, dz], 'target:') };
}

function axisVector(axis: SpecimenAxis, size = 1): Vec3 {
  return [axis === 'x' ? size : 0, axis === 'y' ? size : 0, axis === 'z' ? size : 0];
}

const planeAxes = { XY: ['x', 'y'], XZ: ['x', 'z'], YZ: ['y', 'z'] } as const;

/** Project a free click through the stage position. Only the two displayed axes travel. */
export function clickedPosition(
  viewer: Pick<Scene.ViewerContext, 'nearestPlane' | 'intersectPlane'>,
  screen: Scene.Cursor['screen'],
  center: Vec3
): Partial<StagePosition> | undefined {
  const [a, b] = planeAxes[viewer.nearestPlane];
  const point = viewer.intersectPlane(screen, { center, edges: [axisVector(a), axisVector(b)] });
  if (!point) return;
  return { [a]: point[SPECIMEN_AXES.indexOf(a)], [b]: point[SPECIMEN_AXES.indexOf(b)] };
}

export function withinTravel(target: Partial<StagePosition>, limits: Stage['limits']) {
  return SPECIMEN_AXES.every((axis) => {
    const value = target[axis];
    const range = limits[axis];
    return value === undefined || (range !== undefined && value >= range[0] && value <= range[1]);
  });
}

/** Each cell is one capture shared by the active profile's cameras. Only the
 * stage target has to be within travel. A cropped frame can be off-center. */
export function captureGrid(
  scan: SpecimenAxis,
  at: StagePosition,
  tile: Partial<Record<SpecimenAxis, Span>>,
  limits: Stage['limits']
) {
  function line(axis: SpecimenAxis) {
    const span = tile[axis];
    const travel = limits[axis];
    if (!span || !travel) return;
    const step = span[1] - span[0];
    if (!(step > 0) || !Number.isFinite(step)) return;
    const first = Math.ceil((travel[0] - at[axis]) / step);
    const last = Math.floor((travel[1] - at[axis]) / step);
    if (first > last) return;
    const edge = at[axis] + span[0];
    const index = SPECIMEN_AXES.indexOf(axis);
    return { step, edge, first, last, vector: axisVector(axis, step), index };
  }

  const [a, b] = tiledAxes(scan);
  const u = line(a);
  const v = line(b);
  if (!u || !v) return;
  const corner = (i: number, j: number): Vec3 => {
    const p = { ...at, [a]: u.edge + i * u.step, [b]: v.edge + j * v.step };
    return [p.x, p.y, p.z];
  };
  const plane: Rect = { center: corner(0.5, 0.5), edges: [u.vector, v.vector] };
  const indices = (p: Vec3) => [(p[u.index] - u.edge) / u.step, (p[v.index] - v.edge) / v.step];
  return {
    u,
    v,
    plane,
    corner,
    indices,
    cell(point: Vec3) {
      const [i, j] = indices(point).map(Math.floor);
      if (i < u.first || i > u.last || j < v.first || j > v.last) return;
      return { i, j, target: { [a]: at[a] + i * u.step, [b]: at[b] + j * v.step } };
    }
  };
}

/** Follow the ray from the viewport center to the projected stage. Leave room for
 * the controls above, the scale and readout below, and nearby editing handles. */
export function stageIndicator(
  [x, y]: readonly [number, number],
  width: number,
  height: number,
  obstacles: readonly Scene.LabelBounds[]
) {
  if (!width || !height || (x >= 0 && x <= width && y >= 0 && y <= height)) return;
  const cx = width / 2,
    cy = height / 2;
  const dx = x - cx,
    dy = y - cy;
  const inset = Math.min(26, cx / 2);
  const top = Math.min(68, cy * 0.85),
    bottom = height - Math.min(54, cy * 0.85);
  const horizontal = Math.abs(dx) / (cx - inset);
  const vertical = Math.abs(dy) / (dy < 0 ? cy - top : bottom - cy);
  const ratio = Math.max(horizontal, vertical);
  const alongSide = horizontal >= vertical;
  const left = cx + dx / ratio,
    yPos = cy + dy / ratio;
  const gizmo = { left: width - 96, right: width, top: 0, bottom: 92 };
  // Try the closest gap along this edge before using the original projection.
  const radius = 17;
  const blocked = [gizmo, ...obstacles].flatMap((b) => {
    if (alongSide)
      return left + radius > b.left && left - radius < b.right ? [[b.top - radius, b.bottom + radius]] : [];
    return yPos + radius > b.top && yPos - radius < b.bottom ? [[b.left - radius, b.right + radius]] : [];
  });
  const ideal = alongSide ? yPos : left;
  const [min, max] = alongSide ? [top, bottom] : [inset, width - inset];
  const nearest =
    [ideal, ...blocked.flat()]
      .filter((n) => n >= min && n <= max && !blocked.some(([a, b]) => a < n && n < b))
      .sort((a, b) => Math.abs(a - ideal) - Math.abs(b - ideal))[0] ?? ideal;
  const px = alongSide ? left : nearest,
    py = alongSide ? nearest : yPos;
  return { left: px, top: py, angle: Math.atan2(y - py, x - px) };
}
