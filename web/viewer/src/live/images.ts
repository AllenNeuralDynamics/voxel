import { untrack } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import type { ImageBounds, XYZ } from '../geometry/plane';

export type Range = [low: number, high: number];

/** A low-byte plane followed by a high-byte plane. The producer transfers ownership of pixels. */
export interface Frame {
  id: string;
  layer: 'overview' | 'detail';
  width: number;
  height: number;
  validBits: number;
  source: string;
  /** Fractions of the complete image, before placement. */
  region: ImageBounds;
  pixels: ArrayBuffer;
  sensorWidth?: number;
  position?: XYZ | null;
  /** Only sampled on some overviews. Missing samples keep the previous histogram. */
  histogram?: readonly number[] | null;
}

export interface AutoLevels {
  black: number;
  white: number;
  floor: number;
  ceiling: number;
}

export interface Settings {
  /** A named map or a hex color. Omit to use the source's automatic color. */
  colormap?: string;
  levels?: Range;
  window?: Range;
  autoLevels?: AutoLevels;
}

/** The editable library stays with the host. Viewers only browse and apply its colors. */
export interface Colormaps {
  readonly all: readonly { id: string; name: string }[];
  readonly shownGroups: readonly { id: string; label: string; ids: readonly string[] }[];
  name(id: string): string;
  has(id: string): boolean;
  stops(id: string): string[];
}

/** Channel metadata can exist before the first frame. Omit settings for in-memory edits. */
export interface Channel {
  label?: string;
  active?: boolean;
  muted?: boolean;
  /** Automatic colors, darkest first. Supply a library to allow overrides. */
  stops?: string[];
  colormaps?: Colormaps;
  settings?: {
    /** Stable identity for this camera's settings when the host switches profiles. */
    readonly key?: string;
    get(): Settings;
    set(value: Settings): void;
  };
}

interface Sink {
  upload(frame: Frame): void;
  remove(id: string, layer: Frame['layer']): void;
  clear(): void;
}

export const autoBlack = 1;
export const autoWhite = 99.99;
const grayscale = ['#000000', '#ffffff'];

function percentile(bins: readonly number[], max: number, percent: number) {
  const target = bins.reduce((sum, count) => sum + count, 0) * (percent / 100);
  let seen = 0;
  for (let i = 0; i < bins.length; i++) {
    seen += bins[i];
    if (seen >= target) return Math.round(((i + 1) * (max + 1)) / bins.length);
  }
  return max;
}

function clampRange([low, high]: Range, max: number): Range {
  const black = Math.max(0, Math.min(Math.round(low), max - 1));
  return [black, Math.max(black + 1, Math.min(Math.round(high), max))];
}

/** A stable handle for a camera. All properties read the current channel and current frame set. */
export class Image<F extends Frame = Frame> {
  readonly id: string;
  readonly #images: Images<F>;

  constructor(images: Images<F>, id: string) {
    this.#images = images;
    this.id = id;
  }

  get channel() {
    return this.#images.channels.get(this.id);
  }
  get label() {
    return this.channel?.label ?? this.id;
  }
  /** Metadata objects can be rebuilt while a channel editor has focus. */
  get channelKey() {
    const channel = this.channel;
    return JSON.stringify([this.id, channel?.settings?.key ?? channel?.label]);
  }
  get overview() {
    return this.#images.layer(this.id, 'overview');
  }
  get detail() {
    return this.#images.layer(this.id, 'detail');
  }
  get available() {
    return !!(this.overview || this.detail);
  }
  get histogram() {
    return this.#images.histogram(this.id);
  }
  get maximum() {
    return 2 ** (this.overview?.validBits ?? this.detail?.validBits ?? 16) - 1;
  }
  get automaticStops() {
    return this.channel?.stops ?? grayscale;
  }
  get colormap() {
    const id = this.settings.colormap;
    return id && this.channel?.colormaps?.has(id) ? id : undefined;
  }
  get stops() {
    const choice = this.colormap;
    const library = this.channel?.colormaps;
    return choice && library ? library.stops(choice) : this.automaticStops;
  }
  get settings(): Settings {
    return this.channel?.settings?.get() ?? this.#images.defaults.get(this.id) ?? {};
  }
  get autoLevels(): AutoLevels {
    const saved = this.settings.autoLevels;
    if (!saved) return { black: autoBlack, white: autoWhite, floor: 0, ceiling: this.maximum };
    // Settings can predate the first frame, when the sensor's bit depth was unknown.
    if (saved.ceiling <= this.maximum) return saved;
    const [floor, ceiling] = clampRange([saved.floor, saved.ceiling], this.maximum);
    return { ...saved, floor, ceiling };
  }
  get levels(): Range {
    const saved = this.settings.levels;
    const max = this.maximum;
    if (saved) return clampRange(saved, max);
    const bins = this.histogram;
    if (!bins?.length) return [0, max];
    const { floor, ceiling, black, white } = this.autoLevels;
    return clampRange(
      [
        Math.min(Math.max(floor, percentile(bins, max, black)), ceiling - 1),
        Math.min(ceiling, percentile(bins, max, white))
      ],
      max
    );
  }
  get range(): Range {
    const saved = this.settings.window;
    if (saved) return clampRange(saved, this.maximum);
    const bins = this.histogram;
    if (!bins?.length) return [0, this.maximum];
    const top = bins.findLastIndex((count) => count > 0);
    return [0, Math.max(this.levels[1], Math.round(((top + 1) * (this.maximum + 1)) / bins.length))];
  }

  setColormap(colormap?: string) {
    this.#save({ colormap });
  }
  setLevels(levels?: Range) {
    this.#save({ levels: levels && clampRange(levels, this.maximum) });
  }
  setRange(window?: Range) {
    this.#save({ window: window && clampRange(window, this.maximum) });
  }
  setAutoLevels(value?: AutoLevels) {
    if (!value) return this.#save({ autoLevels: undefined });
    const black = Math.min(99.999, Math.max(0, Math.min(value.black, value.white - 0.001)));
    const white = Math.min(100, Math.max(value.white, black + 0.001));
    const [floor, ceiling] = clampRange([value.floor, value.ceiling], this.maximum);
    this.#save({ autoLevels: { black, white, floor, ceiling } });
  }
  #save(patch: Settings) {
    const next = { ...this.settings, ...patch };
    const binding = this.channel?.settings;
    if (binding) binding.set(next);
    else this.#images.defaults.set(this.id, next);
  }
}

/** Owns exactly the latest decoded buffers. No socket, device or mounted viewer is required. */
export class Images<F extends Frame = Frame> {
  readonly #channels?: () => ReadonlyMap<string, Channel>;
  readonly #automatic = new SvelteMap<string, Channel>();
  readonly #handles = new Map<string, Image<F>>();
  readonly #layers = {
    overview: new SvelteMap<string, F>(),
    detail: new SvelteMap<string, F>()
  };
  readonly #histograms = new SvelteMap<string, readonly number[]>();
  readonly #sinks = new Set<Sink>();
  /** @internal */
  readonly defaults = new SvelteMap<string, Settings>();

  constructor(channels?: () => ReadonlyMap<string, Channel>) {
    this.#channels = channels;
  }

  get channels(): ReadonlyMap<string, Channel> {
    return this.#channels?.() ?? this.#automatic;
  }

  get(id: string) {
    let image = this.#handles.get(id);
    if (!image) {
      image = new Image(this, id);
      this.#handles.set(id, image);
    }
    return image;
  }

  /** @internal */
  layer(id: string, layer: Frame['layer']) {
    return this.#layers[layer].get(id);
  }
  /** @internal */
  histogram(id: string) {
    return this.#histograms.get(id);
  }

  push(frame: F) {
    const { id, layer, source } = frame;
    const other = layer === 'overview' ? 'detail' : 'overview';
    const sibling = this.layer(id, other);
    if (sibling && sibling.source !== source) this.remove(id, other);
    if (this.layer(id, layer)?.source !== source && layer === 'overview') this.#histograms.delete(id);
    if (!this.#channels && !this.#automatic.has(id)) this.#automatic.set(id, {});
    this.#layers[layer].set(id, frame);
    if (layer === 'overview' && frame.histogram) this.#histograms.set(id, frame.histogram);
    for (const sink of this.#sinks) sink.upload(frame);
  }

  remove(id: string, layer: Frame['layer']) {
    if (!this.#layers[layer].delete(id)) return;
    if (layer === 'overview') this.#histograms.delete(id);
    if (!this.#layers.overview.has(id) && !this.#layers.detail.has(id)) this.#automatic.delete(id);
    for (const sink of this.#sinks) sink.remove(id, layer);
  }

  clear() {
    this.#layers.overview.clear();
    this.#layers.detail.clear();
    this.#histograms.clear();
    this.#automatic.clear();
    for (const sink of this.#sinks) sink.clear();
  }

  /** Replay once on attachment, including after a device reset or after acquisition stopped. */
  connect(sink: Sink) {
    untrack(() => {
      for (const layer of Object.values(this.#layers)) {
        for (const frame of layer.values()) sink.upload(frame);
      }
    });
    this.#sinks.add(sink);
    return () => {
      this.#sinks.delete(sink);
    };
  }
}
