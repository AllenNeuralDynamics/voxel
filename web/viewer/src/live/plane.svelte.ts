import { PrefGroup } from '@voxel/kit/pref';

import {
  centerOf,
  clampCenter,
  imageExtent,
  zoomCenter,
  type ImageBounds,
  type ImagingPlane,
  type PlanePoint
} from '../geometry/plane';
import { Display } from './controls/settings.svelte';
import type { Ruler } from './inspection';
import { cameraIds, geometryKey, pixelPlane, type Columns, type Layout, type Source } from './source';

export interface Viewport {
  box: ImageBounds;
  scale: number;
}
interface Options {
  persist?: string;
  layout?: Layout;
  columns?: Columns;
}

/** Navigation belongs to one calibrated plane, independent of mounted canvases. */
export class Plane {
  readonly source: Source;
  readonly geometry: ImagingPlane;
  readonly extent: ImageBounds;
  readonly display: Display;
  #zoom = $state(1);
  #center = $state.raw<PlanePoint>();
  #tool = $state<'pan' | 'measure'>('pan');
  ruler = $state.raw<Ruler>();

  constructor(source: Source, geometry: ImagingPlane, options: Options = {}) {
    this.source = source;
    this.geometry = geometry;
    this.extent = imageExtent(Object.values(geometry.pictures));
    const key = JSON.stringify(Object.keys(geometry.pictures).sort());
    this.display = new Display(options.persist ? new PrefGroup(options.persist) : undefined, key, options);
  }

  get calibrated() {
    return this.source.planes !== undefined;
  }
  get tool() {
    return this.#tool;
  }
  set tool(value: 'pan' | 'measure') {
    if (value !== 'measure') this.ruler = undefined;
    this.#tool = value;
  }
  get layout() {
    return this.display.layout.get();
  }
  set layout(value: Layout) {
    this.display.layout.set(value);
  }
  get columns() {
    return this.display.columns.get();
  }
  set columns(value: Columns) {
    this.display.columns.set(value);
  }

  readonly cameras = $derived.by(() => cameraIds(this.geometry, this.source.images, this.layout));
  readonly images = $derived.by(() =>
    this.cameras.map((id) => this.source.images.get(id)).filter((image) => image.available)
  );

  get zoom() {
    return this.#zoom;
  }
  get center() {
    return this.#center ?? centerOf(this.extent);
  }
  get zoomed() {
    return this.zoom > 1;
  }

  fit() {
    this.#zoom = 1;
    this.#center = undefined;
  }

  moveTo(point: PlanePoint) {
    if (!this.zoomed) return;
    this.#center = clampCenter(point, this.extent);
  }

  zoomAt(at: PlanePoint, factor: number, maximum = 64, minimum = 1) {
    const next = Math.min(Math.max(1, maximum), Math.max(minimum, this.zoom * factor));
    if (Math.abs(next - 1) < 0.0001) return this.fit();
    const center = zoomCenter(at, this.center, next / this.zoom);
    this.#zoom = next;
    if (this.zoomed) this.moveTo(center);
    else this.#center = undefined;
  }

  /** Scale in plane units per CSS pixel. */
  viewport(width: number, height: number): Viewport {
    const scale =
      Math.max(this.extent.width / Math.max(1, width), this.extent.height / Math.max(1, height)) / this.zoom;
    const [x, y] = this.center;
    return {
      scale,
      box: {
        left: x - (width * scale) / 2,
        top: y - (height * scale) / 2,
        width: width * scale,
        height: height * scale
      }
    };
  }
}

/** Keep this collection above panes that can remount. Reuse only views
 * whose cameras, calibration and instrument source still match. */
export function createPlanes(source: Source, options: Options = {}) {
  let previous = new Map<string, Plane>();
  const current = $derived.by(() => {
    const next = new Map<string, Plane>();
    for (const geometry of source.planes ?? [pixelPlane(source.images)]) {
      const key = geometryKey(geometry);
      next.set(key, previous.get(key) ?? new Plane(source, geometry, options));
    }
    previous = next;
    return [...next.values()];
  });
  return {
    get current() {
      return current;
    }
  };
}
