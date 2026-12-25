import { project, type Frame } from './camera/camera.ts';
import { boxCorners, type Box, type LineSet, type Vec3 } from './geometry.ts';

type Shape = Box | LineSet;

export interface Anchor {
  /** For disjoint shapes label the first visible part and avoid covering the others. */
  readonly position: Vec3 | Shape | readonly Shape[];
  readonly placement?: 'center' | 'top-start';
  /** Reserve space for a preferred label before considering its neighbours. */
  readonly priority?: boolean;
  /** Hold a label at a viewer-relative pixel during direct manipulation. */
  readonly pinned?: readonly [number, number];
  /** Viewer-relative CSS bounds, or undefined when culled. */
  readonly onplace?: (bounds: LabelBounds | undefined) => void;
  /** Screen-space adjustment in CSS pixels. */
  readonly offset?: readonly [number, number];
}

export interface LabelBounds {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

function disjoint(position: Anchor['position']): position is readonly Shape[] {
  return Array.isArray(position) && typeof position[0] !== 'number';
}

function projectAnchor(frame: Frame, position: Vec3 | Shape) {
  if (!('edges' in position) && !('segments' in position)) {
    const [x, y] = project(frame, position);
    return { left: x, right: x, top: y, bottom: y, start: x, end: x };
  }
  const vertices = 'segments' in position ? position.segments.flat() : boxCorners(position);
  const corners = vertices.map((corner) => project(frame, corner));
  const x = corners.map(([x]) => x);
  const y = corners.map(([, y]) => y);
  const top = Math.min(...y);
  // In oblique views the upper-left corner of the enclosing rectangle can be far
  // away from the geometry. Align with the actual top edge or vertex instead.
  const edge = corners.filter(([, y]) => y - top < 1).map(([x]) => x);
  return {
    left: Math.min(...x),
    right: Math.max(...x),
    top,
    bottom: Math.max(...y),
    start: Math.min(...edge),
    end: Math.max(...edge)
  };
}

function overlaps(a: LabelBounds, b: LabelBounds) {
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

interface Label {
  anchor: Anchor;
  width: number;
  height: number;
}

/** Lay out the native hit areas and visible labels in the same CSS pixel coordinates. */
export function placeLabels<T extends Label>(frame: Frame, labels: Iterable<T>, inset = 0) {
  const placed = new Map<T, LabelBounds>();
  const targets = new Map<T, ReturnType<typeof projectAnchor>>();
  const obstacles: LabelBounds[] = [];
  for (const label of labels) {
    if (!label.width || !label.height || label.width > frame.width || label.height > frame.height) continue;
    const { position, pinned } = label.anchor;
    if (pinned) {
      const left = Math.round(pinned[0]),
        top = Math.round(pinned[1]);
      placed.set(label, { left, top, right: left + label.width, bottom: top + label.height });
      continue;
    }
    for (const part of disjoint(position) ? position : [position]) {
      const rect = projectAnchor(frame, part);
      if (rect.right < 0 || rect.bottom < 0 || rect.left > frame.width || rect.top > frame.height) continue;
      obstacles.push(rect);
      if (!targets.has(label)) targets.set(label, rect);
    }
  }
  const taken: LabelBounds[] = [...placed.values()];
  const topInset = Math.min(inset, frame.height * 0.2);
  // The scale and readout take one line. Leave a label's worth of the fit margin
  // below the scene even when the taller toolbar fills the space above it.
  const bottomInset = Math.min(topInset, 38);
  // Preserve source order within each group.
  const ordered = [...targets].sort(([a], [b]) => Number(!!b.anchor.priority) - Number(!!a.anchor.priority));
  for (const [label, target] of ordered) {
    const { anchor, width, height } = label;
    const [dx, dy] = anchor.offset ?? [0, 0];
    const x = (target.left + target.right) / 2;
    const y = (target.top + target.bottom) / 2;
    const candidate = (x: number, y: number) => {
      const left = Math.min(frame.width - width, Math.max(anchor.priority ? 22 : 0, Math.round(x + dx)));
      const top = Math.round(y + dy);
      return { left, top, right: left + width, bottom: top + height };
    };
    let box: LabelBounds | undefined;
    if (anchor.placement === 'top-start') {
      // Prefer the upper edge. Try other edges before covering a nearby object.
      // Leave room for direct manipulation at the vertices of an active shape.
      const gap = anchor.priority ? 7 : 0;
      const above = Math.floor(target.top) - height - gap;
      const choices = [
        candidate(Math.min(target.start, (target.start + target.end - width) / 2), above),
        candidate(target.end - width, above),
        candidate(target.start, above),
        candidate(target.left, Math.ceil(target.bottom) + gap),
        candidate(target.right - width, Math.ceil(target.bottom) + gap),
        candidate(Math.ceil(target.right) + gap, y - height / 2),
        candidate(Math.floor(target.left) - width - gap, y - height / 2)
      ].filter(
        (r) =>
          r.top >= topInset &&
          r.bottom <= frame.height - bottomInset &&
          !overlaps(r, target) &&
          !taken.some((p) => overlaps(r, p))
      );
      box = choices.find((r) => !obstacles.some((p) => overlaps(r, p)));
      if (!box && anchor.priority) {
        // Keep the active label reachable even when the shape fills the view.
        box = choices[0] ?? candidate(target.start + 10, Math.min(frame.height - height, Math.max(topInset, above)));
      }
    } else {
      // Centered point annotations may coincide at different depths.
      const ideal = candidate(x - width / 2, y - height / 2);
      const top = Math.max(0, Math.min(ideal.top, frame.height - height));
      const column = taken.filter((p) => p.left < ideal.right && p.right > ideal.left).sort((a, b) => a.top - b.top);
      let at = top;
      for (const p of column) if (at < p.bottom && at + height > p.top) at = p.bottom;
      if (at + height > frame.height) {
        at = top;
        for (const p of column.reverse()) if (at < p.bottom && at + height > p.top) at = p.top - height;
      }
      if (at >= 0) box = { ...ideal, top: at, bottom: at + height };
    }
    if (box) {
      placed.set(label, box);
      taken.push(box);
    }
  }
  return placed;
}
