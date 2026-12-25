import { SvelteMap } from 'svelte/reactivity';

import { Pref, PrefGroup } from '@voxel/kit/pref';

import { isLayout, type Layout } from '../overlay/layout';
import { restoreCamera } from './camera/camera';
import type { Tool } from './camera/navigation';
import { type Background, Display } from './controls/display.svelte';
import { type SavedCamera, parseCamera } from './scene';

/** One reset group for the app. Each persistent view owns a prefix within it. */
export const preferences = new PrefGroup('scene');

export class Settings {
  readonly key?: string;
  readonly #local = new SvelteMap<string, string>();

  constructor(key?: string) {
    this.key = key;
  }

  /** Custom controls can use the same bindings and reset behavior as built-in controls. */
  pref<T>(name: string, initial: T, check: (value: unknown) => boolean = (value) => typeof value === typeof initial) {
    if (this.key) return preferences.pref<T>(this.key + ':' + encodeURIComponent(name), initial, check);
    return new Pref<T>(
      initial,
      () => this.#local.get(name),
      (value) => {
        if (value === undefined) this.#local.delete(name);
        else this.#local.set(name, JSON.stringify(value));
      },
      check
    );
  }
}

interface LayerDefaults {
  visible?: boolean;
  opacity?: number;
}

class LayerSettings extends Settings {
  defaults = $state.raw<LayerDefaults>();
  readonly #visible = $derived(this.pref('visible', this.defaults?.visible ?? true));
  readonly #opacity = $derived(
    this.pref('opacity', this.defaults?.opacity ?? 1, (v) => typeof v === 'number' && v >= 0 && v <= 1)
  );

  get visible() {
    return this.#visible.get();
  }
  set visible(value: boolean) {
    this.#visible.set(value);
  }
  get opacity() {
    return this.#opacity.get();
  }
  set opacity(value: number) {
    this.#opacity.set(value);
  }
}

export type LayerState = Pick<LayerSettings, 'visible' | 'opacity' | 'pref'>;

export interface ViewOptions {
  /** Optional storage prefix for preferences and the tab-local camera. */
  persist?: string;
  /** Use the viewer's first available tool if this one is unavailable. */
  tool?: Tool;
  /** Page background when the user's Display preference is Default. */
  background?: Background;
  gridVisible?: boolean;
}

// Only the mounted Viewer reads or writes the retained pose.
export const cameraMemory = Symbol('cameraMemory');

/** Retained presentation state for one viewer, independent of its canvas and geometry. */
export class View {
  readonly #key?: string;
  readonly #layers = new Map<string, LayerSettings>();
  readonly #background: Background;
  readonly #tool;
  readonly #layout;
  readonly display: Display;
  readonly [cameraMemory]: CameraMemory;

  constructor({ persist, tool, background = 'black', gridVisible = true }: ViewOptions = {}) {
    this.#key = persist ? encodeURIComponent(persist) : undefined;
    const settings = new Settings(this.#key && this.#key + ':viewer:default');
    this.#background = background;
    this.display = new Display(settings, gridVisible);
    this.#tool = settings.pref<Tool | undefined>('tool', tool, (v) => v === 'pan' || v === 'orbit' || v === 'none');
    this.#layout = settings.pref<Layout>('overlay', {}, isLayout);
    this[cameraMemory] = new CameraMemory(settings.key);
  }

  /** A lookup without defaults may precede the layer's declaration. */
  layer(id: string, defaults?: LayerDefaults): LayerState {
    let layer = this.#layers.get(id);
    if (!layer) {
      layer = new LayerSettings(this.#key && this.#key + ':layer:' + encodeURIComponent(id));
      this.#layers.set(id, layer);
    }
    if (defaults) layer.defaults ??= defaults;
    return layer;
  }

  get background(): Background {
    const color = this.display.background;
    return color === 'default' ? this.#background : color;
  }

  get tool() {
    return this.#tool.get();
  }
  set tool(value: Tool | undefined) {
    this.#tool.set(value);
  }

  get overlay() {
    return this.#layout.get();
  }
  set overlay(layout: Layout) {
    this.#layout.set(layout);
  }
}

/** Always retain the pose with the View. Only persistent views also write it to this tab. */
class CameraMemory {
  #latest?: SavedCamera;
  readonly #key?: string;
  #timer?: ReturnType<typeof setTimeout>;
  #pending?: SavedCamera;

  constructor(key?: string) {
    if (key) this.#key = 'voxel:camera:' + key;
  }

  read(sceneId?: string) {
    const saved = this.#latest;
    if (saved && saved.sceneId === sceneId) {
      return { camera: restoreCamera(saved.pose), orientation: saved.orientation, framing: saved.framing };
    }
    this.#latest = undefined;
    if (!this.#key) return;
    try {
      const text = sessionStorage.getItem(this.#key);
      return text ? parseCamera(text, sceneId) : undefined;
    } catch {
      return;
    }
  }

  save(snapshot: SavedCamera) {
    this.#latest = snapshot;
    if (!this.#key) return;
    this.#pending = snapshot;
    clearTimeout(this.#timer);
    this.#timer = setTimeout(this.flush, 200);
  }

  readonly flush = () => {
    clearTimeout(this.#timer);
    if (!this.#pending || !this.#key) return;
    try {
      sessionStorage.setItem(this.#key, JSON.stringify(this.#pending));
    } catch {
      // Camera navigation must still work if the browser blocks storage.
    }
    this.#pending = undefined;
  };
}
