import { vec3d, type Quatd } from 'wgpu-matrix';

/** Specimen coordinates and signed edge vectors in micrometres. */
export type Vec3 = readonly [number, number, number];
export type RGB = readonly [number, number, number];

export type Segment = readonly [Vec3, Vec3];

/** A wireframe or a set of disjoint segments belonging to one item. */
export interface LineSet {
  readonly segments: readonly Segment[];
}

/** Connected vertices in traversal order. A closed line includes the return to the first point. */
export interface Polyline {
  readonly points: readonly Vec3[];
  readonly closed?: boolean;
}

export type LineGeometry = LineSet | Polyline;

/** The source points determine the extent independently of any viewer. */
interface ViewGeometry<T> {
  readonly points: readonly Vec3[];
  resolve(rotation: Quatd): T;
}

export type LineSource = LineGeometry | ViewGeometry<LineGeometry>;

export interface Box {
  readonly center: Vec3;
  readonly edges: readonly [Vec3, Vec3, Vec3];
}

/** A finite, possibly oblique detector plane. Edges span the full image. */
export interface Rect {
  readonly center: Vec3;
  readonly edges: readonly [Vec3, Vec3];
}

/** Shapes with the same ID within one layer represent one logical item. */
export interface Item {
  readonly id: string;
  readonly label?: string;
  readonly color?: RGB;
}

export type BoxItem = Box & Item;
export type RectItem = Rect & Item;
export type PointItem = Item & { readonly position: Vec3 };
export type LineItem = Item & LineSource;

/** Convex outline as seen by each orthographic viewer, retaining the original world vertices. */
export function projectedHull(input: readonly Vec3[]): ViewGeometry<Polyline> {
  const points = input.map((point): Vec3 => [...point]);
  return { points, resolve: (rotation) => convexOutline(points, rotation) };
}

function convexOutline(points: readonly Vec3[], rotation: Quatd): Polyline {
  // Work relative to one vertex. Quantize in physical units so zoom and pan cannot change the hull.
  const sorted = points.map((point) => {
    const [x, y] = vec3d.transformQuat(vec3d.subtract(point, points[0]), rotation);
    return { point, x: Math.round(x * 1e9), y: Math.round(y * 1e9) };
  });
  sorted.sort((a, b) => a.x - b.x || a.y - b.y);
  function chain() {
    const side: typeof sorted = [];
    for (const p of sorted) {
      while (side.length > 1) {
        const a = side[side.length - 2],
          b = side[side.length - 1];
        if ((b.x - a.x) * (p.y - a.y) > (b.y - a.y) * (p.x - a.x)) break;
        side.pop();
      }
      side.push(p);
    }
    side.pop();
    return side;
  }
  const lower = chain();
  sorted.reverse();
  const ring = [...lower, ...chain()];
  return { points: ring.map(({ point }) => point), closed: ring.length > 2 };
}

export function boxFromBounds({ x, y, z }: Record<'x' | 'y' | 'z', readonly [number, number]>): Box {
  return {
    center: [(x[0] + x[1]) / 2, (y[0] + y[1]) / 2, (z[0] + z[1]) / 2],
    edges: [
      [x[1] - x[0], 0, 0],
      [0, y[1] - y[0], 0],
      [0, 0, z[1] - z[0]]
    ]
  };
}

/** Each bit chooses the low or high end of one signed edge. */
export function boxCorners({ center, edges }: Box) {
  return Array.from({ length: 8 }, (_, mask) => {
    const point = vec3d.copy(center);
    edges.forEach((edge, i) => vec3d.addScaled(point, edge, mask & (1 << i) ? 0.5 : -0.5, point));
    return point;
  });
}

export function rectCorners({ center, edges: [u, v] }: Rect) {
  return [
    [-1, -1],
    [1, -1],
    [1, 1],
    [-1, 1]
  ].map(([a, b]) => vec3d.addScaled(vec3d.addScaled(center, u, a / 2), v, b / 2));
}

/** A layer can take a shared value or derive it from each original input row. */
export type Accessor<T, V> = V | ((item: T, index: number) => V);

export function read<T, V>(source: Accessor<T, V>, item: T, index: number): V {
  return typeof source === 'function' ? (source as (item: T, index: number) => V)(item, index) : source;
}

export type DataProps<T, Shape, Native = Shape> = {
  data: readonly T[];
  itemId?: Accessor<T, string>;
  itemLabel?: Accessor<T, string>;
} & ([T] extends [Native] ? { geometry?: Accessor<T, Shape> } : { geometry: Accessor<T, Shape> });

export function identity<T>(item: T, index: number, id?: Accessor<T, string>, label?: Accessor<T, string>) {
  const source = item as Partial<Item>;
  return {
    id: read(id, item, index) ?? String(source.id ?? index),
    label: read(label, item, index) ?? source.label
  };
}

export function itemColor<T>(item: T, index: number, color?: Accessor<T, RGB>): RGB | undefined {
  return read(color, item, index) ?? (item as Partial<Item>).color;
}
