import type { RectItem, Scene, Vec3 } from '@voxel/viewer';

import { SPECIMEN_AXES, type Span, type SpecimenAxis } from '../../models/instrument/config.ts';
import type { FollowThreshold } from '../../models/instrument/plan.ts';

export function deviceName(id: string) {
  return id.charAt(0).toUpperCase() + id.slice(1).replace(/[_-]/g, ' ');
}

export type Divider = FollowThreshold & { id: string };

/** A divider cuts the specimen perpendicular to the rule's physical axis. */
export function zoneSlices(dividers: Divider[], bounds: Record<SpecimenAxis, Span | undefined>): RectItem[] {
  const { x, y, z } = bounds;
  if (!x || !y || !z) return [];
  const center = [x, y, z].map(([a, b]) => (a + b) / 2);
  const edges: Vec3[] = [
    [x[1] - x[0], 0, 0],
    [0, y[1] - y[0], 0],
    [0, 0, z[1] - z[0]]
  ];
  const result: RectItem[] = [];
  for (const { id, rule, at } of dividers) {
    const axis = SPECIMEN_AXES.indexOf(rule.axis);
    const [low, high] = [x, y, z][axis];
    if (at < low || at > high) continue;
    const [a, b, c] = center.with(axis, at);
    result.push({ id, center: [a, b, c], edges: [edges[(axis + 1) % 3], edges[(axis + 2) % 3]] });
  }
  return result;
}

type Projection = Pick<Scene.ViewerContext, 'width' | 'height' | 'plane' | 'project' | 'pose'>;
export interface Guide {
  divider: Divider;
  nx: number;
  ny: number;
  x: number;
  y: number;
  angle: number;
  band: number;
  stacked: boolean;
  grip?: { left: number; top: number; before: boolean; compact: boolean; bounds: Scene.LabelBounds };
}

/** The projected axis is the normal to the line, including on reverse faces and rolled planes.
 * Clip the grip's travel along the line to the viewer, independently of specimen framing. */
export function projectDividers(
  view: Projection,
  dividers: Divider[],
  obstacles: Scene.LabelBounds[] = [],
  active?: Guide
): Guide[] {
  const { plane, width, height } = view;
  if (!plane || !width || !height) return [];
  const { scale, center } = view.pose;
  const used = obstacles.slice();
  // The toolbar and the orientation gizmo occupy the upper edge.
  used.push({ left: 0, top: 0, right: width, bottom: 54 }, { left: width - 94, top: 0, right: width, bottom: 96 });
  const caption = 20 + Math.min(160, width * 0.4);
  function grip(left: number, top: number, before: boolean, compact: boolean) {
    const bounds = {
      left: left - (before && !compact ? caption : 16),
      right: left + (!before && !compact ? caption : 16),
      top: top - 13,
      bottom: top + (compact ? 13 : 36)
    };
    return { left, top, before, compact, bounds };
  }
  // Keep the top grip in its original DOM order so uncovering the grip below preserves keyboard focus.
  const coordinate = (d: Divider) => d.rule.axis + ':' + d.at;
  const groups = Map.groupBy(dividers, coordinate);
  return dividers.flatMap<Guide>((divider) => {
    const group = groups.get(coordinate(divider))!;
    if (divider !== (group.find((d) => d.id === active?.divider.id) ?? group.at(-1))) return [];
    const { at, rule } = divider;
    if (!plane.includes(rule.axis.toUpperCase())) return [];
    const axis = SPECIMEN_AXES.indexOf(rule.axis);
    const step: [number, number, number] = [...center];
    step[axis] += 1000;
    const [px, py] = view.project(step);
    const nx = (px - width / 2) / (1000 * scale),
      ny = (py - height / 2) / (1000 * scale);
    const distance = (at - center[axis]) * scale;
    const reach = (Math.abs(nx) * width + Math.abs(ny) * height) / 2;
    if (Math.abs(distance) > reach + rule.margin * scale) return [];
    const x = width / 2 + nx * distance,
      y = height / 2 + ny * distance;
    const vertical = Math.abs(nx) >= Math.abs(ny);
    const sign = vertical ? Math.sign(nx) : -Math.sign(ny);
    const dx = -ny * sign,
      dy = nx * sign;
    let start = -Infinity,
      end = Infinity;
    function clip(origin: number, step: number, low: number, high: number) {
      if (Math.abs(step) < 1e-8) return;
      const a = (low - origin) / step,
        b = (high - origin) / step;
      start = Math.max(start, Math.min(a, b));
      end = Math.min(end, Math.max(a, b));
    }
    clip(x, dx, 0, width);
    clip(y, dy, 0, height);
    const line = {
      divider,
      nx,
      ny,
      x,
      y,
      angle: Math.atan2(dy, dx),
      band: rule.margin * 2 * scale,
      stacked: group.length > 1
    };
    if (Math.abs(distance) > reach) return [{ ...line, grip: undefined }];
    // Keep the grip under the pointer when a second divider is uncovered or crossed.
    if (active?.grip && active.divider.id === divider.id) {
      const left = Math.round(active.grip.left + x - active.x);
      const top = Math.round(active.grip.top + y - active.y);
      return [{ ...line, grip: grip(left, top, active.grip.before, active.grip.compact) }];
    }
    const fullStart = start,
      fullEnd = end;
    clip(x, dx, 24, width - 24);
    clip(y, dy, Math.min(70, height / 3), height - 52);
    if (end < start) start = end = (fullStart + fullEnd) / 2;
    // Positions stay on the same guide. Prefer the leading edge, then its opposite,
    // then a second row. If no caption fits, expose it only on interaction.
    const stride = vertical ? 52 : caption + 18;
    const candidates = [start, end, start + stride, end - stride, (start + end) / 2];
    const places = candidates
      .filter((t) => t >= start && t <= end)
      .map((t) => ({
        left: Math.round(Math.max(16, Math.min(width - 16, x + dx * t))),
        top: Math.round(Math.max(12, Math.min(height - 36, y + dy * t)))
      }));
    for (const compact of [false, true]) {
      for (const { left, top } of places) {
        for (const before of [false, true]) {
          if (before ? left < caption : left + caption > width) continue;
          const handle = grip(left, top, before, compact);
          const box = handle.bounds;
          if (used.some((b) => box.left < b.right && box.right > b.left && box.top < b.bottom && box.bottom > b.top))
            continue;
          used.push(box);
          return [{ ...line, grip: handle }];
        }
      }
    }
    const { left, top } = places[0];
    return [{ ...line, grip: grip(left, top, left > width / 2, true) }];
  });
}
