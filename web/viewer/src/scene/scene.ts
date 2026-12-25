import {
  cameraPose,
  fit,
  restoreCamera,
  unproject,
  type Bounds,
  type Camera,
  type CameraPose,
  type Frame,
  type Viewport
} from './camera/camera.ts';
import { planeCoordinates, type referenceGrid } from './camera/orientations.ts';
import { background, type Intersection, type Hit, type Primitive } from './layer.ts';

export function union(bounds: (Bounds | undefined)[]) {
  let result: Bounds | undefined;
  for (const box of bounds) {
    if (!box) continue;
    if (!result) result = { lo: [...box.lo], hi: [...box.hi] };
    else
      for (let i = 0; i < 3; i++) {
        result.lo[i] = Math.min(result.lo[i], box.lo[i]);
        result.hi[i] = Math.max(result.hi[i], box.hi[i]);
      }
  }
  return result;
}

function* intersections(
  primitives: readonly Primitive[],
  camera: Camera,
  x: number,
  y: number
): Generator<Intersection> {
  for (const [primitiveIndex, primitive] of primitives.entries()) {
    if (!primitive.visible) continue;
    const mask = primitive.interactive;
    if (mask === false) continue;
    for (const hit of primitive.geometry.hits(camera, x, y, mask === true ? undefined : mask)) {
      yield { primitive, primitiveIndex, ...hit };
    }
  }
}

/** Screen markers paint over the scene in draw order. For boxes the nearest surface wins,
 * with primitive order, priority and stable source order breaking ties. */
function frontToBack(a: Intersection, b: Intersection) {
  const markerA = a.primitive.representation.kind !== 'boxes';
  const markerB = b.primitive.representation.kind !== 'boxes';
  if (markerA && markerB) {
    if (a.primitive !== b.primitive) return b.primitiveIndex - a.primitiveIndex;
    const values = a.primitive.order?.values;
    return (values && values[b.index] - values[a.index]) || b.index - a.index;
  }
  if (markerA !== markerB) return markerA ? -1 : 1;
  if (background(a.primitive) !== background(b.primitive)) return background(a.primitive) ? 1 : -1;
  if (Math.abs(a.depth - b.depth) > 1e-9) return b.depth - a.depth;
  if (a.primitive !== b.primitive) return a.primitiveIndex - b.primitiveIndex;
  const values = a.primitive.order?.values;
  return (values && values[b.index] - values[a.index]) || a.index - b.index;
}

/** Hover and double-click only need the front item. Avoid sorting or projecting every hit. */
export function firstIntersection(primitives: readonly Primitive[], camera: Camera, x: number, y: number) {
  let first: Intersection | undefined;
  for (const hit of intersections(primitives, camera, x, y)) {
    if (!first || frontToBack(hit, first) < 0) first = hit;
  }
  return first;
}

export function toHit(camera: Camera, x: number, y: number, hit: Intersection): Hit {
  return {
    layerId: hit.primitive.layerId,
    itemId: hit.id,
    index: hit.index,
    depth: hit.depth,
    position: hit.position ?? unproject(camera, x, y, hit.depth)
  };
}

export interface Cursor {
  /** CSS pixels from the viewer's top left. */
  readonly screen: readonly [number, number];
  /** Physical coordinates in µm across the whole aligned plane, even in empty space. */
  readonly plane?: ReturnType<typeof planeCoordinates>;
  /** The foremost interactive item, including its world position in µm. */
  readonly hit?: Hit;
}

/** A single pick feeds both continuous coordinates and item boundary events. */
export function cursorAt(
  primitives: readonly Primitive[],
  { camera, width, height }: Frame,
  screen: Cursor['screen'],
  reference: ReturnType<typeof referenceGrid>
) {
  const x = screen[0] - width / 2;
  const y = screen[1] - height / 2;
  const target = firstIntersection(primitives, camera, x, y);
  const cursor: Cursor = {
    screen,
    plane: planeCoordinates(camera, x, y, reference),
    hit: target && toHit(camera, x, y, target)
  };
  return { target, cursor };
}

export function hitTest(
  primitives: readonly Primitive[],
  { camera, width, height }: Frame,
  screen: readonly [number, number]
): Hit[] {
  const x = screen[0] - width / 2;
  const y = screen[1] - height / 2;
  return Array.from(intersections(primitives, camera, x, y))
    .sort(frontToBack)
    .map((hit) => toHit(camera, x, y, hit));
}

export function frameScene(
  bounds: Bounds | undefined,
  rotation: Camera['rotation'],
  { width, height }: Viewport,
  padding = { x: 16, y: 16 }
) {
  return fit(bounds, rotation, {
    width: Math.max(width * 0.5, width - 2 * padding.x),
    height: Math.max(height * 0.5, height - 2 * padding.y)
  });
}

type FrameMode = 'auto' | 'all' | 'manual' | { layerId: string };

export interface SavedCamera {
  sceneId?: string;
  orientation: string;
  pose: CameraPose;
  framing: FrameMode;
}

/** Only restore a complete pose for the content currently displayed. */
export function parseCamera(text: string, sceneId?: string) {
  try {
    // Existing tabs saved the orientation ID as "view".
    const saved: SavedCamera & { view?: string } = JSON.parse(text);
    const { orientation = saved.view, pose, framing } = saved;
    if (saved.sceneId !== sceneId || typeof orientation !== 'string') return;
    if (
      framing !== 'auto' &&
      framing !== 'all' &&
      framing !== 'manual' &&
      (typeof framing !== 'object' || typeof framing?.layerId !== 'string')
    )
      return;
    if (
      !Array.isArray(pose.center) ||
      pose.center.length !== 3 ||
      !Array.isArray(pose.rotation) ||
      pose.rotation.length !== 4 ||
      !pose.rotation.every(Number.isFinite)
    )
      return;
    return { camera: restoreCamera(pose), orientation, framing };
  } catch {
    return;
  }
}

/** A manual camera survives resizing and live updates. A new acquisition starts framed. */
export class Framing {
  private readonly padding?: () => { x: number; y: number };

  constructor(padding?: () => { x: number; y: number }) {
    this.padding = padding;
  }

  private opened = false;
  private sceneId?: string;
  private primitives: readonly Primitive[] = [];
  private initialFit: readonly string[] = [];
  private viewport: Viewport = { width: 0, height: 0 };
  private mode: FrameMode | { layerId: string; items: ReadonlySet<string> } = 'auto';

  snapshot(camera: Camera, orientation: string): SavedCamera | undefined {
    if (!this.opened && this.mode !== 'manual') return;
    // A framed set belongs to the current data. Keep its framing without reviving item IDs.
    const framing = typeof this.mode === 'object' && 'items' in this.mode ? 'manual' : this.mode;
    return { sceneId: this.sceneId, orientation, pose: cameraPose(camera), framing };
  }

  restore(sceneId: string | undefined, mode: FrameMode) {
    this.sceneId = sceneId;
    this.mode = mode;
    this.opened = false;
  }

  update(
    camera: Camera,
    primitives: readonly Primitive[],
    viewport: Viewport,
    sceneId?: string,
    initialFit: readonly string[] = []
  ) {
    if (this.sceneId !== sceneId) this.restore(sceneId, 'auto');
    const resized = viewport.width !== this.viewport.width || viewport.height !== this.viewport.height;
    this.primitives = primitives;
    this.initialFit = initialFit;
    this.viewport = viewport;
    // Geometry updates refresh the targets of later commands without moving the camera.
    if (this.mode === 'manual' || (this.opened && !resized)) return;
    if (!primitives.some((primitive) => primitive.geometry.world))
      return this.opened ? undefined : frameScene(undefined, camera.rotation, viewport);
    if (
      !this.opened &&
      initialFit.length &&
      !primitives.some((primitive) => initialFit.includes(primitive.layerId) && primitive.geometry.world)
    )
      return;
    this.opened = true;
    return this.fit(camera.rotation, camera.scale);
  }

  manual() {
    this.mode = 'manual';
  }

  focus(camera: Camera, layerId: string, items?: readonly string[]) {
    this.mode = items ? { layerId, items: new Set(items) } : { layerId };
    return this.fit(camera.rotation, camera.scale);
  }

  frame(camera: Camera) {
    this.mode = 'all';
    return this.fit(camera.rotation, camera.scale);
  }

  orient(camera: Camera, rotation: Camera['rotation']) {
    return this.mode === 'manual' ? { ...camera, rotation } : this.fit(rotation, camera.scale);
  }

  private fit(rotation: Camera['rotation'], scale: number) {
    const visible = this.primitives.filter((primitive) => primitive.visible);
    const mode = this.mode;
    let bounds: Bounds | undefined;
    // A single item can have geometry in several primitives of the same layer.
    function boundsOf(content: readonly Primitive[], layerId?: string, items?: ReadonlySet<string>) {
      return union(
        content.map((p) =>
          layerId === undefined || p.layerId === layerId ? p.geometry.bounds(rotation, items) : undefined
        )
      );
    }

    if (typeof mode === 'object') {
      // Explicit landmarks can be framed without making their outlines visible.
      bounds = 'items' in mode ? boundsOf(this.primitives, mode.layerId, mode.items) : boundsOf(visible, mode.layerId);
      if (!bounds) this.mode = 'auto';
    }

    // An acquisition can load with all layers hidden. Prepare a camera for
    // the first reveal without moving it on each visibility toggle.
    const content = visible.length ? visible : this.primitives;
    if (this.mode === 'auto') {
      for (const id of this.initialFit) {
        bounds = boundsOf(content, id);
        if (bounds) break;
      }
    }
    bounds ??= boundsOf(content);
    const pose = frameScene(bounds, rotation, this.viewport, this.padding?.());
    if (bounds && bounds.hi[0] === bounds.lo[0] && bounds.hi[1] === bounds.lo[1]) pose.scale = scale;
    return pose;
  }
}
