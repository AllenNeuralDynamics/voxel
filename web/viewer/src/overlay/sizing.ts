/** Border boxes in CSS pixels. Each range describes one usable arrangement. */
export interface Size {
  width: number;
  height: number;
}
export interface SizeRange {
  min: Size;
  ideal: Size;
  max: Size;
  /** Prefer showing all content to a smaller scrollport. */
  fallback?: number;
}

export type Resize = boolean | 'horizontal' | 'vertical';
export type Axis = keyof Size;
export const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

export interface Request {
  ranges: readonly SizeRange[];
  size?: Size;
  /** During a drag, follow the pointer and keep the current range for ties. */
  current?: number;
}

export function fixed(size: Size): SizeRange {
  return { min: size, ideal: size, max: size };
}

export function fit(item: Request, room: Size, along: Axis) {
  const across = along === 'width' ? 'height' : 'width';
  const current = item.current === undefined ? undefined : item.ranges[item.current];
  const dragging = current && current.min.width <= room.width && current.min.height <= room.height;
  let best: (Size & { index: number; distance: number; fallback: number; depth: number }) | undefined;
  for (const [index, range] of item.ranges.entries()) {
    const { min, ideal, max } = range;
    if (min.width > room.width || min.height > room.height) continue;
    const target = item.size ?? ideal;
    const width = clamp(target.width, min.width, Math.min(room.width, max.width));
    const height = clamp(target.height, min.height, Math.min(room.height, max.height));
    const distance = item.size ? Math.hypot(width - target.width, height - target.height) : 0;
    const depth = ideal[across];
    const fallback = range.fallback ?? 0;
    const candidate = { width, height, index, distance, depth, fallback };
    if (!best) {
      best = candidate;
      continue;
    }
    // Keep the frame under the pointer even when showing more content would
    // be possible at a different size. A smaller viewport can still reflow
    // a saved preference that no longer fits.
    const reflow = !dragging && distance > 0 && best.distance > 0;
    if (fallback !== best.fallback && (reflow || distance === best.distance)) {
      if (fallback < best.fallback) best = candidate;
    } else if (distance !== best.distance) {
      if (distance < best.distance) best = candidate;
    } else if (index === item.current || (best.index !== item.current && depth < best.depth)) {
      best = candidate;
    }
  }
  return best;
}

export function isSize(value: unknown): value is Size {
  return (
    typeof value === 'object' &&
    value !== null &&
    'width' in value &&
    typeof value.width === 'number' &&
    Number.isFinite(value.width) &&
    value.width > 0 &&
    'height' in value &&
    typeof value.height === 'number' &&
    Number.isFinite(value.height) &&
    value.height > 0
  );
}

/** Save the visible result. A constrained axis that didn't move keeps its previous preference. */
export function preferredSize(previous: Size | null, start: Size, end: Size): Size | null {
  if (start.width === end.width && start.height === end.height) return previous;
  return {
    width: previous && start.width === end.width ? previous.width : end.width,
    height: previous && start.height === end.height ? previous.height : end.height
  };
}
