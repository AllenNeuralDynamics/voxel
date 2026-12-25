import {
  alignments,
  byOrder,
  edges,
  horizontal,
  same,
  sizeKey,
  type Corner,
  type Destination,
  type Edge,
  type Frame,
  type Frames,
  type Item,
  type Layout
} from './layout.ts';
import type { Size } from './sizing.ts';

export interface Drop extends Destination {
  index: number;
}

export function members(items: readonly Item[], id: string, to: Destination) {
  return items.filter((i) => i.id !== id && i.movable && same(i, to)).sort(byOrder);
}

/** Hit-test the original frames so that the preview cannot move its own target. */
export function destination(
  root: Size,
  items: readonly Item[],
  frames: Frames,
  id: string,
  x: number,
  y: number
): Drop | undefined {
  const { width, height } = root;
  const distances = { top: y, right: width - x, bottom: height - y, left: x };
  let edge = edges.reduce((a, b) => (distances[a] < distances[b] ? a : b));
  if (distances[edge] < -16) return;
  const pos = (e: Edge) => (horizontal(e) ? x : y);
  let align = alignments[Math.min(2, Math.max(0, Math.floor((3 * pos(edge)) / (horizontal(edge) ? width : height))))];
  let neighbor: Item | undefined;
  let closest = 10;
  for (const other of items) {
    const r = frames.get(other.id);
    if (other.id === id || !other.movable || !r) continue;
    const distance = Math.hypot(Math.max(0, r.x - x, x - r.x - r.width), Math.max(0, r.y - y, y - r.y - r.height));
    if (distance < closest) {
      closest = distance;
      neighbor = other;
    }
  }
  if (neighbor) ({ edge, align } = neighbor);
  else if (distances[edge] > Math.min(76, Math.max(32, Math.min(width, height) * 0.22))) return;
  const group = members(items, id, { edge, align });
  const before = (item: Item) => {
    const box = frames.get(item.id);
    return box && pos(edge) < (horizontal(edge) ? box.x + box.width / 2 : box.y + box.height / 2);
  };
  const index = neighbor ? group.indexOf(neighbor) + Number(!before(neighbor)) : group.findIndex(before);
  return { edge, align, index: index < 0 ? group.length : index };
}

export function reorder(layout: Layout, items: readonly Item[], id: string, to: Drop): Layout {
  const group = members(items, id, to).map((i) => i.id);
  group.splice(to.index, 0, id);
  const next = { ...layout };
  group.forEach((key, order) => (next[key] = { ...layout[key], edge: to.edge, align: to.align, order }));
  return next;
}

export function sized(layout: Layout, item: Item, value?: Size): Layout {
  const { id, edge, align } = item;
  const saved = layout[id];
  const sizes = { ...saved?.sizes };
  const key = sizeKey(item, edge);
  if (value) sizes[key] = { width: value.width, height: value.height };
  else delete sizes[key];
  return { ...layout, [id]: { ...saved, edge, align, sizes } };
}

const inward: Record<Edge, [Corner, Corner]> = {
  top: ['bottom-left', 'bottom-right'],
  bottom: ['top-left', 'top-right'],
  left: ['top-right', 'bottom-right'],
  right: ['top-left', 'bottom-left']
};

/** Use the trailing corner unless the item is anchored there. */
export function resizeCorner({ edge, align }: Destination) {
  return inward[edge][align === 'end' ? 0 : 1];
}

export function resize(
  root: Size,
  items: readonly Item[],
  frames: Frames,
  item: Item,
  dx: number,
  dy: number,
  gap: number
) {
  const corner = resizeCorner(item);
  const initial = frames.get(item.id)!;
  const row = horizontal(item.edge);
  const along = row ? 'width' : 'height';
  const size: Size = { width: initial.width, height: initial.height };
  const x = item.resizable === 'vertical' ? 0 : dx * (corner.endsWith('right') ? 1 : -1);
  const y = item.resizable === 'horizontal' ? 0 : dy * (corner.startsWith('bottom') ? 1 : -1);
  const pos = row ? 'x' : 'y',
    cross = row ? 'y' : 'x',
    depth = row ? 'height' : 'width';
  const far = item.edge === 'bottom' || item.edge === 'right';
  const baseline = (f: Frame) => f[cross] + (far ? f[depth] : 0);
  const line = items.filter((i) => {
    const frame = frames.get(i.id);
    return frame && same(i, item) && (i.movable || i.resizable) && baseline(frame) === baseline(initial);
  });
  const boxes = line.map((i) => frames.get(i.id)!);
  const first = Math.min(...boxes.map((b) => b[pos]));
  const last = Math.max(...boxes.map((b) => b[pos] + b[along]));
  let low = 0,
    high = root[along];
  for (const box of frames.values()) {
    if (
      boxes.includes(box) ||
      box[cross] + box[depth] + gap <= initial[cross] ||
      initial[cross] + initial[depth] + gap <= box[cross]
    )
      continue;
    if (box[pos] + box[along] <= first) low = Math.max(low, box[pos] + box[along] + gap);
    if (box[pos] >= last) high = Math.min(high, box[pos] - gap);
  }
  const delta = row ? x : y;
  const forward = row ? corner.endsWith('right') : corner.startsWith('bottom');
  const left = first - low,
    right = high - last;
  // Grow symmetrically until the far side is blocked. Then only
  // the side under the grip can expand, up to its own limit.
  let change = delta;
  if (item.align === 'center') {
    if (delta > 0) {
      const gain = Math.min(delta, forward ? right : left);
      change = gain + Math.min(gain, forward ? left : right);
    } else change = delta - Math.max(0, -delta - Math.abs(first + last - root[along]));
  }
  size[along] = Math.max(1, initial[along] + Math.min(change, left + right));
  size[depth] = Math.max(1, initial[depth] + (row ? y : x));
  return size;
}
