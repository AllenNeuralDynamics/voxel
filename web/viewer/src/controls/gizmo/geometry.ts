import { faceOf, stageAxes } from '../../axes.ts';

export const gizmoStyles = ['off', 'axes', 'cube'] as const;
export type GizmoStyle = (typeof gizmoStyles)[number];

/** Project unit axes into an SVG centered at the origin. Positive depth faces the camera. */
export function projectAxes(
  project: (vector: (typeof stageAxes)[number]['vector'], index: number) => [x: number, y: number, depth: number]
) {
  return stageAxes.map((axis, i) => {
    const { name, plane } = axis;
    const [x, y, depth] = project(axis.vector, i);
    const length = Math.hypot(x, y);
    return {
      name,
      plane,
      positive: faceOf(axis, true),
      negative: faceOf(axis, false),
      x,
      y,
      depth,
      length,
      ux: x / (length || 1),
      uy: y / (length || 1)
    };
  });
}

export type Axis = ReturnType<typeof projectAxes>[number];

export const armLength = 34;
export const hubSize = 13;
export const tipRadius = 2.55;
// The hub's projected corners can reach half the cube's space diagonal.
export const tipThreshold = ((Math.sqrt(3) * hubSize) / 2 + tipRadius) / armLength;
const cubeSize = 40;
const tipGap = 8;

/** Draw both arms from one endpoint. Only extend an axis when two projected tips would overlap. */
export function axisTips(axes: Axis[]) {
  const visible = axes.filter((axis) => axis.length > tipThreshold);
  const tips = visible.map((axis, i) => {
    let length = armLength * axis.length;
    for (const [j, other] of visible.entries()) {
      // Extend the longer projection, breaking ties in stage order for both viewers.
      const difference = axis.length - other.length;
      if (Math.abs(difference) < 1e-6 ? i <= j : difference < 0) continue;
      // Resolve the nearest end of the other axis along and across this one.
      const across = armLength * (axis.ux * other.y - axis.uy * other.x);
      if (Math.abs(across) >= tipGap) continue;
      const along = armLength * Math.abs(axis.ux * other.x + axis.uy * other.y);
      length = Math.max(length, along + Math.sqrt(tipGap ** 2 - across ** 2));
    }
    return { axis, x: length * axis.ux, y: length * axis.uy };
  });

  // A transparent click target must not cover the adjacent tip in an oblique view.
  return tips.map((tip) => {
    let hitRadius = 13;
    for (const other of tips) {
      if (other === tip) continue;
      const same = Math.hypot(tip.x - other.x, tip.y - other.y);
      const opposite = Math.hypot(tip.x + other.x, tip.y + other.y);
      hitRadius = Math.min(hitRadius, same / 2, opposite / 2);
    }
    return { ...tip, hitRadius };
  });
}

/** Opposite corners of the projected cube are symmetric about the origin. */
export function cubeBounds(axes: Axis[]) {
  const width = cubeSize * axes.reduce((sum, axis) => sum + Math.abs(axis.x), 0);
  const height = cubeSize * axes.reduce((sum, axis) => sum + Math.abs(axis.y), 0);
  return { width, height };
}

/** The cube has a constant world size. Only its projection changes during an orbit. */
export function cubeFaces(axes: Axis[], size = cubeSize) {
  const half = size / 2;
  return axes.flatMap((axis, i) => {
    const facing = Math.abs(axis.depth);
    if (facing < 1e-6) return [];
    const side = Math.sign(axis.depth) * half;
    const x = side * axis.x;
    const y = side * axis.y;
    const u = axes[(i + 1) % 3];
    const v = axes[(i + 2) % 3];
    const corners = [
      [-half, -half],
      [half, -half],
      [half, half],
      [-half, half]
    ].map(([a, b]) => [x + a * u.x + b * v.x, y + a * u.y + b * v.y]);
    // Match the stage presets. Front looks from −Y, while Top and Right look from +Z and +X.
    const reverse = side > 0 !== stageAxes[i].positive;
    // Keep the side labels upright along the horizontal edge of their plane.
    const baseline = axes[i === 0 ? 1 : 0];
    const angle = (Math.atan2(baseline.y, baseline.x) * 180) / Math.PI;
    const tilt = axis.plane === 'XY' ? 0 : angle > 90 ? angle - 180 : angle < -90 ? angle + 180 : angle;
    return [{ axis, face: side > 0 ? axis.positive : axis.negative, reverse, corners, x, y, facing, tilt }];
  });
}
