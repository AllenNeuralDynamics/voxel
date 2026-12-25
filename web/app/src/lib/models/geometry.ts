import type { Image, Transform } from '$lib/api/generated';

type Vector = [number, number, number];

/** Signed vectors in specimen XYZ order. The edges follow frame, row, column order. */
export interface Footprint {
  center: Vector;
  edges: [Vector, Vector, Vector];
}

function xyz(value: (axis: 'x' | 'y' | 'z') => number): Vector {
  return [value('x'), value('y'), value('z')];
}

/** Pixels span their full width. The sweep spans the centers of the first and last exposures. */
export function footprint({ origin, shape, steps }: Transform): Footprint {
  const center = xyz((axis) =>
    steps.reduce((at, step, i) => at + (step[axis] * Math.max(0, shape[i] - 1)) / 2, origin[axis])
  );
  const edge = (i: number) => xyz((axis) => steps[i][axis] * (i === 0 ? Math.max(0, shape[i] - 1) : shape[i]));
  return { center, edges: [edge(0), edge(1), edge(2)] };
}

/** The recorded transform spans the planned sweep. Collected counts exclude dropped frames,
 * whose inclusive ranges are in acquisition order even on a reverse scan. */
export function* collectedTransforms({ transform, frames_collected, dropped }: Image): Generator<Transform> {
  if (!frames_collected) return;
  const { shape, steps, origin } = transform;
  if (frames_collected === shape[0]) {
    yield transform;
    return;
  }
  let start = 0;
  let remaining = frames_collected;
  for (let i = 0; remaining > 0 && start < shape[0]; i++) {
    const gap = dropped[i];
    const count = Math.min(remaining, (gap?.first ?? shape[0]) - start);
    if (count > 0) {
      const [x, y, z] = xyz((axis) => origin[axis] + start * steps[0][axis]);
      yield { origin: { x, y, z }, shape: [count, shape[1], shape[2]], steps };
      remaining -= count;
    }
    if (!gap) break;
    start = gap.last + 1;
  }
}

/** Transform the detector's pixel edges directly. Going through the center can round a shared edge
 * differently for two cameras and give coincident tiles different keys. */
export function imageCorners({ origin, shape, steps }: Transform): Transform['origin'][] {
  const [frames, rows, columns] = shape;
  const [frame, row, column] = steps;
  const points: Transform['origin'][] = [];
  for (const f of [0, Math.max(0, frames - 1)]) {
    for (const [r, c] of [
      [0, 0],
      [0, columns],
      [rows, columns],
      [rows, 0]
    ]) {
      const at = (axis: keyof Transform['origin']) =>
        origin[axis] + (r - 0.5) * row[axis] + (c - 0.5) * column[axis] + f * frame[axis];
      points.push({ x: at('x'), y: at('y'), z: at('z') });
    }
  }
  return points;
}

// Corner order can reverse with scan or detector direction. Ignore sub-nanometre noise.
export function footprintKey(transform: Transform) {
  return imageCorners(transform)
    .map(({ x, y, z }) => [x, y, z].map((v) => Math.round(v * 1e6)).join(','))
    .sort()
    .join(';');
}

/** Physically coincident images can have different sampling, scan directions and frame counts. */
export function footprintGroups<T extends { transform: Transform }>(images: readonly T[]) {
  if (images.length <= 1) return images.length ? [images] : [];
  return Map.groupBy(images, ({ transform }) => footprintKey(transform)).values();
}

const axes = ['x', 'y', 'z'] as const;

/** Associate sizes with specimen axes only when the three image steps follow distinct axes.
 * Otherwise keep the array dimensions in column, row, frame order. */
export function geometryOf({ origin, shape, steps }: Transform) {
  const spacing = steps.map(({ x, y, z }) => Math.hypot(x, y, z));
  const indices = axes.map((axis) =>
    steps.findIndex(
      (step, i) => spacing[i] > 0 && axes.every((other) => other === axis || Math.abs(step[other]) < spacing[i] * 1e-9)
    )
  );
  const aligned = !indices.includes(-1);
  const order = aligned ? indices : [2, 1, 0];
  return {
    aligned,
    position: axes.map((axis) => origin[axis]),
    pixels: order.map((i) => shape[i]),
    sampling: order.map((i) => spacing[i])
  };
}

export function geometryGroups(images: readonly { camera: string; image: Pick<Image, 'transform'> }[]) {
  const groups = new Map<string, { cameras: string[]; transform: Transform }>();
  for (const {
    camera,
    image: { transform }
  } of images) {
    // Group by the recorded transform, before rounding or losing signed directions.
    const { shape, origin, steps } = transform;
    const key = JSON.stringify([shape, ...[origin, ...steps].map((v) => axes.map((axis) => v[axis]))]);
    const group = groups.get(key);
    if (group) group.cameras.push(camera);
    else groups.set(key, { cameras: [camera], transform });
  }
  return [...groups.values()];
}
