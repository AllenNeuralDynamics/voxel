import { createContext, getContext, onMount, setContext, untrack, type Snippet } from 'svelte';
import { SvelteMap, SvelteSet } from 'svelte/reactivity';

import type { Camera, CameraPose, Plane } from './camera/camera';
import type { CameraActions, FitTarget } from './camera/navigation';
import type { NamedOrientation } from './camera/orientations';
import type { ControlState } from './controls/display.svelte';
import type { Vec3, Rect } from './geometry';
import type { HtmlAnchor } from './html';
import type { Hit, Primitive, primitiveEvents } from './layer';
import type { Cursor } from './scene';
import type { LayerState, View } from './state.svelte';

/** The nearest viewer. Access the getters directly to follow state changes. */
export interface ViewerContext extends CameraActions {
  readonly view: View;
  readonly canvas: HTMLCanvasElement;
  readonly width: number;
  readonly height: number;
  /** Physical plane of the actual camera, including reversed and rolled orientations. */
  readonly plane: Plane | undefined;
  /** Most face-on stage plane, even for an oblique view. */
  readonly nearestPlane: Plane;
  /** Updates within the same item. Absent outside the canvas or during a camera gesture. */
  readonly cursor: Cursor | undefined;
  /** The fixed pick while the canvas context menu is open. */
  readonly menuTarget?: Cursor;
  focus(): void;
  project(point: Vec3): readonly [number, number];
  readonly orientation: string | undefined;
  readonly canFit: boolean;
  center(position: Vec3): void;
  /** All interactive hits at a viewer-relative CSS pixel, in visual order. */
  hitTest(screen: readonly [number, number]): readonly Hit[];
  intersectPlane(screen: readonly [number, number], plane: Rect): Vec3 | undefined;
  /** Current pose, including intermediate frames of camera animations. */
  readonly pose: CameraPose;
  setPose(pose: CameraPose): void;
}

/** One user-facing layer can draw any number of primitives. */
export interface LayerContext extends LayerState {
  readonly id: string;
  readonly label?: string;
  readonly count?: number;
  readonly shortcut?: string;
  /** Replaces the viewer grid behind the canvas without affecting camera framing. */
  readonly grid?: Snippet;
  /** Nested menus can portal into the viewer, outside the scrollable layer panel. */
  readonly settings?: Snippet<[fallback: boolean, portal: HTMLElement]>;
}

interface Entry {
  layer: LayerContext;
  primitive: Primitive;
  events: ReturnType<typeof primitiveEvents>;
}

interface RegisteredLayer {
  layer: LayerContext;
  entries: SvelteSet<Entry>;
}

/** The built-in controls also need the current projection and the canvas they belong to. */
interface MountedViewer extends ViewerContext {
  controlKey(event: KeyboardEvent): void;
  registerHtml(anchor: HtmlAnchor): () => void;
  /** Drag distance in CSS pixels, shared by the canvas and orientation controls. */
  orbitBy(dx: number, dy: number): void;
  readonly active: NamedOrientation;
  readonly camera: Camera;
  readonly element: HTMLElement;
  readonly readout?: string;
  readonly layers: readonly LayerContext[];
  registerLayer(entry: RegisteredLayer): () => void;
  canFitTarget(target: FitTarget): boolean;
  readonly metricGrid: boolean;
  readonly controls: ControlState;
  readonly fallback: boolean;
  readonly fullscreen: boolean;
  readonly canFullscreen: boolean;
  toggleFullscreen(): Promise<void>;
  readonly canStep: boolean;
  readonly customDoubleClick: boolean;
}

const [getViewer, setViewer] = createContext<MountedViewer>();
const layerKey = Symbol('Scene.Layer');
export { getViewer };

export function provideViewer(viewer: MountedViewer) {
  setContext(layerKey, undefined);
  return setViewer(viewer);
}

export function useViewer(): ViewerContext {
  return getViewer();
}

/** Registrations exist only as long as the components that draw them. */
export function createLayers() {
  const layers = new SvelteMap<string, RegisteredLayer>();
  return {
    get entries() {
      return [...layers.values()].flatMap(({ entries }) => [...entries]);
    },
    get layers() {
      return [...layers.values()].map(({ layer }) => layer);
    },
    register(entry: RegisteredLayer) {
      const { id } = entry.layer;
      if (!id || untrack(() => layers.has(id)))
        throw new Error('Scene.Layer requires a unique, nonempty ID within its Viewer: ' + id);
      layers.set(id, entry);
      return () => {
        layers.delete(id);
      };
    }
  };
}

export function provideLayer(layer: LayerContext) {
  if (getContext(layerKey)) throw new Error('Scene.Layer cannot be nested in another Scene.Layer');
  return setContext(layerKey, { layer, entries: new SvelteSet<Entry>() });
}

function getLayer() {
  const entry = getContext<RegisteredLayer | undefined>(layerKey);
  if (!entry) throw new Error('Scene primitives require a Scene.Layer');
  return entry;
}

export function useLayer(): LayerContext {
  return getLayer().layer;
}

export function registerPrimitive(primitive: Primitive, events: Entry['events']) {
  const { layer, entries } = getLayer();
  onMount(() => {
    const entry = { layer, primitive, events };
    entries.add(entry);
    return () => {
      entries.delete(entry);
    };
  });
}
