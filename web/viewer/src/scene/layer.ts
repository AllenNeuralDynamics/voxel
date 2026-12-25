import type { Bounds, Camera, Frame } from './camera/camera';
import type { Accessor, Item, RGB, Vec3 } from './geometry';
import type { BoxContent } from './layers/boxes/layer';
import type { LineContent } from './layers/lines';
import type { PointContent } from './layers/points';

/** An immutable geometry snapshot lives independently of the GPU device. */
export interface Geometry<T extends Item = Item> {
  readonly data: readonly T[];
  labels: ReadonlyMap<string, string>;
  world: Bounds | undefined;
  bounds(rotation: Camera['rotation'], ids?: ReadonlySet<string>): Bounds | undefined;
  hits(camera: Camera, x: number, y: number, mask?: readonly boolean[]): Iterable<GeometryHit>;
}

interface GeometryHit {
  id: string;
  index: number;
  depth: number;
  position?: Vec3;
}

/** Resolve accessors once per data change, independently of the geometry and the pointer. */
export function interactionMask<T>(data: readonly T[], interactive: Accessor<T, boolean> = true) {
  return typeof interactive === 'function' ? data.map(interactive) : interactive;
}

export interface RenderFrame extends Frame {
  /** Vertical space reserved for viewer controls when placing labels around geometry. */
  labelInset?: number;
  /** Resolve uncolored marks and interaction contrast per viewer, even for shared layers. */
  light?: boolean;
  /** In planar views, avoid drawing coincident background rectangles twice. */
  rectangles?: number[][];
}

const darkInk: RGB = [0, 0, 0];
const lightInk: RGB = [1, 1, 1];
export function foreground(frame: RenderFrame) {
  return frame.light ? darkInk : lightInk;
}

export interface PrimitiveDisplay<Interactive = boolean | readonly boolean[]> {
  visible?: boolean;
  opacity?: number;
  /** Include this primitive or individual source rows in hit testing. Defaults to true. */
  interactive?: Interactive;
}

/** Cache the per-primitive order independently of geometry, paint and pointer movement. */
export function drawOrder<T>(data: readonly T[], priority?: Accessor<T, number>, overlay = false) {
  if (typeof priority !== 'function') return;
  const values = data.map((item, i) => {
    const value = priority(item, i);
    return Number.isFinite(value) ? value : 0;
  });
  if (values.every((v) => v === values[0])) return;
  return {
    values,
    indices: values.map((_, i) => i).sort((a, b) => (overlay ? values[a] - values[b] : values[b] - values[a]))
  };
}

/** One logical item can have several camera footprints. Index them once per geometry revision. */
export function itemRows(geometry: Geometry) {
  const rows = new Map<string, number[]>();
  geometry.data.forEach(({ id }, i) => {
    const group = rows.get(id);
    if (group) group.push(i);
    else rows.set(id, [i]);
  });
  return rows;
}

export function highlightRows<S>(
  rows: ReadonlyMap<string, readonly number[]>,
  id: string | undefined,
  style: (index: number) => S
) {
  const indices = id === undefined ? undefined : rows.get(id);
  if (indices) return new Map(indices.map((i) => [i, style(i)]));
}

export interface Content {
  order?: ReturnType<typeof drawOrder>;
  readonly layerId?: string;
  geometry: Geometry;
  display?: PrimitiveDisplay;
}

export type Representation =
  | { kind: 'boxes'; content: BoxContent }
  | { kind: 'lines'; content: LineContent }
  | { kind: 'points'; content: PointContent };

export interface Primitive {
  readonly order?: ReturnType<typeof drawOrder>;
  readonly layerId: string;
  readonly geometry: Geometry;
  readonly visible: boolean;
  readonly interactive: boolean | readonly boolean[];
  readonly representation: Representation;
}

export function createPrimitive(representation: Representation): Primitive {
  const { content } = representation;
  return {
    representation,
    get layerId() {
      return content.layerId ?? '';
    },
    get geometry() {
      return content.geometry;
    },
    get visible() {
      return (content.display?.visible ?? true) && (content.display?.opacity ?? 1) > 0;
    },
    get interactive() {
      return content.display?.interactive ?? true;
    },
    get order() {
      return content.order;
    }
  };
}

export function background({ representation }: Primitive) {
  return representation.kind === 'boxes' && representation.content.display?.placement === 'background';
}

export interface BoxRenderer {
  prepare(origin: readonly number[], frame: RenderFrame): void;
  draw(pass: GPURenderPassEncoder, phase: 'fill' | 'outline'): void;
  dispose(): void;
}

export interface Intersection extends GeometryHit {
  primitive: Primitive;
  primitiveIndex: number;
}

export interface Hit {
  layerId: string;
  itemId: string;
  /** Source row within the hit primitive. Multiple shapes can share an item ID. */
  index: number;
  /** Signed depth in camera space, in µm. Larger values are closer. */
  depth: number;
  /** World coordinates in µm at the surface, or the center of a point marker. */
  position: Vec3;
}

type ItemHandler<T, E = PointerEvent> = (event: E, item: T, hit: Hit) => void;

/** The foremost interactive row handles the event. An absent handler falls back to the viewer. */
export interface PrimitiveEvents<T> {
  onclick?: ItemHandler<T>;
  /** Prevent the native event to replace the default camera framing. */
  ondblclick?: ItemHandler<T, MouseEvent>;
  oncontextmenu?: ItemHandler<T>;
  /** Call preventDefault to take the gesture away from the camera. */
  onpointerdown?: ItemHandler<T>;
  /** The native pointer event that crossed into this row. */
  onpointerenter?: ItemHandler<T>;
  /** There is no pointer event when the camera moves or the row disappears. */
  onpointerleave?: (event: PointerEvent | undefined, item: T, hit: Hit) => void;
}

export interface PrimitiveProps<T> extends PrimitiveEvents<T>, PrimitiveDisplay<Accessor<T, boolean>> {
  /** Within a primitive higher values win ties. Never overrides physical depth. */
  priority?: Accessor<T, number>;
  /** Bind an item ID to share a temporary highlight with another view or a list. */
  highlighted?: string;
}

export type PointerAction = 'onclick' | 'onpointerdown' | 'oncontextmenu';
export type ViewerHandler<E = PointerEvent> = (
  event: E,
  hit: Hit | undefined,
  screen: readonly [number, number]
) => void;

/** Keep typed rows on the input side. Geometry contains only the index of its source row. */
export function primitiveEvents<T>(
  data: () => readonly T[],
  handlers: () => PrimitiveEvents<T>,
  highlight: { get(): string | undefined; set(id: string | undefined): void }
) {
  // A late leave from another viewer must not release a newer preview of the same ID.
  let owner: object | undefined;
  return {
    handles(action: PointerAction | 'ondblclick') {
      return !!handlers()[action];
    },
    dispatch(action: PointerAction, event: PointerEvent, hit: Hit) {
      const handler = handlers()[action];
      if (!handler) return false;
      handler(event, data()[hit.index], hit);
      return true;
    },
    doubleClick(event: MouseEvent, hit: Hit) {
      const handler = handlers().ondblclick;
      handler?.(event, data()[hit.index], hit);
      return !!handler;
    },
    enter(event: PointerEvent, hit: Hit) {
      const token = (owner = {});
      highlight.set(hit.itemId);
      // The source array can change before the pointer leaves this row.
      const item = data()[hit.index];
      handlers().onpointerenter?.(event, item, hit);
      return (next?: PointerEvent) => {
        if (owner === token) {
          owner = undefined;
          if (highlight.get() === hit.itemId) highlight.set(undefined);
        }
        handlers().onpointerleave?.(next, item, hit);
      };
    }
  };
}
