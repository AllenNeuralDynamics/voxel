import { isSize, clamp, fit, type Axis, type Request, type Resize, type Size } from './sizing.ts';

export const edges = ['top', 'bottom', 'left', 'right'] as const;
export const alignments = ['start', 'center', 'end'] as const;
export type Edge = (typeof edges)[number];
export type Align = (typeof alignments)[number];
export type Corner = 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right';
export const opposite: Record<Edge, Edge> = { left: 'right', right: 'left', top: 'bottom', bottom: 'top' };
export const horizontal = (edge: Edge) => edge === 'top' || edge === 'bottom';

export interface Destination {
  edge: Edge;
  align: Align;
}
export interface Placement extends Destination {
  order?: number;
  sizes?: Record<string, Size>;
}
export type Layout = Record<string, Placement>;
export interface Item extends Destination, Request {
  id: string;
  order?: number;
  movable?: boolean;
  resizable?: Resize;
  sizeKey?: string;
}
export interface Frame extends Size {
  x: number;
  y: number;
  index: number;
}
export type Frames = Map<string, Frame>;

export function isLayout(value: unknown): value is Layout {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  return Object.values(value).every(
    (p) =>
      p &&
      edges.includes(p.edge) &&
      alignments.includes(p.align) &&
      (p.order === undefined || Number.isFinite(p.order)) &&
      (!p.sizes || (typeof p.sizes === 'object' && Object.values(p.sizes).every(isSize)))
  );
}

export const same = (a: Destination, b: Destination) => a.edge === b.edge && a.align === b.align;
export const byOrder = (a: Item, b: Item) => (a.order ?? 0) - (b.order ?? 0);
export const sizeKey = (item: Item, edge: Edge) =>
  (horizontal(edge) ? 'horizontal' : 'vertical') + (item.sizeKey ? '/' + item.sizeKey : '');

export function resolve(item: Item, layout: Layout): Item {
  const saved = Object.hasOwn(layout, item.id) ? layout[item.id] : undefined;
  if (!saved) return item;
  const { edge, align, order } = item.movable ? saved : item;
  const size = item.resizable ? saved.sizes?.[sizeKey(item, edge)] : undefined;
  return { ...item, edge, align, order, size };
}

// Work in edge-local coordinates. The first axis runs left to right or
// top to bottom. Depth always increases toward the middle of the viewer.
interface Space {
  start: number;
  end: number;
  near: number;
  far: number;
}
function local(edge: Edge, root: Size, box: Frame): Space {
  const row = horizontal(edge);
  const start = row ? box.x : box.y;
  const near =
    edge === 'top'
      ? box.y
      : edge === 'left'
        ? box.x
        : edge === 'bottom'
          ? root.height - box.y - box.height
          : root.width - box.x - box.width;
  return { start, end: start + (row ? box.width : box.height), near, far: near + (row ? box.height : box.width) };
}

function frame(edge: Edge, root: Size, at: number, depth: number, size: Size, index: number): Frame {
  const { width, height } = size;
  const x = horizontal(edge) ? at : edge === 'left' ? depth : root.width - depth - width;
  const y = !horizontal(edge) ? at : edge === 'top' ? depth : root.height - depth - height;
  return { x, y, width, height, index };
}

// A usable strip starts at this edge or just beyond an obstruction. For
// each possible depth, subtract the occupied intervals along the strip.
function* strips(edge: Edge, root: Size, placed: Frames, gap: number) {
  const length = horizontal(edge) ? root.width : root.height;
  const depth = horizontal(edge) ? root.height : root.width;
  const boxes = Array.from(placed.values(), (box) => local(edge, root, box)).sort((a, b) => a.start - b.start);
  const offsets = new Set([0, ...boxes.map((b) => b.far + gap)]);
  const limits = new Set([depth, ...boxes.map((b) => b.near - gap)]);
  for (const near of offsets) {
    for (const far of limits) {
      if (far <= near) continue;
      let start = 0;
      for (const b of boxes) {
        if (b.far + gap <= near || b.near - gap >= far) continue;
        if (start < b.start - gap) yield { start, end: b.start - gap, near, far };
        start = Math.max(start, b.end + gap);
      }
      if (start < length) yield { start, end: length, near, far };
    }
  }
}

function dimensions(axis: Axis, length: number, depth: number) {
  return axis === 'width' ? { width: length, height: depth } : { height: length, width: depth };
}

// Reserve room for each sibling before assigning the remaining space.
// The order within a line is independent of how wide the items are.
function line(items: Item[], strip: Space, along: Axis, gap: number, root: Size) {
  const depth = strip.far - strip.near;
  const across = along === 'width' ? 'height' : 'width';
  let room = strip.end - strip.start - gap * (items.length - 1);
  const floors = items.map((item) =>
    Math.min(...item.ranges.filter((r) => r.min[across] <= depth).map((r) => r.min[along]))
  );
  let reserved = floors.reduce((sum, n) => sum + n, 0);
  if (room < reserved) return;
  const sizes = [];
  let fallback = 0,
    distance = 0;
  for (const [i, item] of items.entries()) {
    reserved -= floors[i];
    const roomForItem = dimensions(along, room - reserved, depth);
    // Prefer scrolling to covering most of a small canvas. A deliberate
    // resize can still use the full depth of the strip.
    const limit = root[across] / 2;
    const shallow = !item.size && depth > limit && item.ranges.some((r) => r.fallback);
    const size = (shallow && fit(item, { ...roomForItem, [across]: limit }, along)) || fit(item, roomForItem, along);
    if (!size) return;
    room -= size[along];
    fallback += size.fallback;
    distance += size.distance;
    sizes.push(size);
  }
  return { sizes, length: strip.end - strip.start - room, fallback, distance };
}

function better(a: number[], b: number[]) {
  const first = a.findIndex((v, i) => v !== b[i]);
  return first >= 0 && a[first] < b[first];
}

function pack(items: Item[], root: Size, placed: Frames, gap: number) {
  const { edge, align } = items[0];
  const along = horizontal(edge) ? 'width' : 'height';
  while (items.length) {
    const options = [...strips(edge, root, placed, gap)];
    let best: { score: number[]; frames: Frames } | undefined;
    // Wrap a suffix of the group only when it cannot fit in one line.
    for (let n = items.length; n > 0 && !best; n--) {
      const group = items.slice(0, n);
      for (const strip of options) {
        const run = line(group, strip, along, gap, root);
        if (!run) continue;
        const target = (root[along] - run.length) * (align === 'start' ? 0 : align === 'end' ? 1 : 0.5);
        let at = clamp(target, strip.start, strip.end - run.length);
        const score = [strip.near, run.distance, run.fallback, Math.abs(at - target), strip.start - strip.end];
        if (best && !better(score, best.score)) continue;
        const frames: Frames = new Map();
        for (const [i, size] of run.sizes.entries()) {
          frames.set(group[i].id, frame(edge, root, at, strip.near, size, size.index));
          at += size[along] + gap;
        }
        best = { score, frames };
      }
    }
    if (!best) return;
    for (const [id, box] of best.frames) placed.set(id, box);
    items = items.slice(best.frames.size);
  }
}

/** Fixed controls get first choice. Keep corners clear before centering
 * a group. Preview and commit both call this same function. */
export function arrange(root: Size, items: readonly Item[], gap: number): Frames {
  const frames: Frames = new Map();
  for (const flexible of [false, true]) {
    for (const edge of edges) {
      for (const align of ['start', 'end', 'center'] as const) {
        const group = items.filter(
          (i) => !!(i.movable || i.resizable) === flexible && i.edge === edge && i.align === align
        );
        if (group.length) pack(group.sort(byOrder), root, frames, gap);
      }
    }
  }
  return frames;
}
