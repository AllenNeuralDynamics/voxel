import { untrack } from 'svelte';

import { FrameOrder } from '$lib/api/feed/frame-order';
import type { DecodedLiveFrame, LiveLayer, LiveSourceHeader, LiveWorkerEvent } from '$lib/api/feed/frames';
import { LiveStream } from '$lib/api/feed/stream';
import type { Topics } from '$lib/api/feed/topics.svelte';
import { Live } from '@voxel/viewer';
import type { ImageBounds, ImagingPlane } from '@voxel/viewer/geometry';

import { AreaCamera } from './device';
import type { InstrumentSession } from './session.svelte';

/** The instrument's `view.live`. `stream_revision` goes up whenever older frames are no longer valid. */
interface LiveViewInfo {
  planes: ImagingPlane[];
  stream_revision: number;
}

/** The part of the sensor that a frame covers, in fractions of the full readout. */
export function frameRegion(header: LiveSourceHeader): ImageBounds {
  const rect = header.source_rect_px;
  return {
    left: rect.x / header.sensor_width,
    top: rect.y / header.sensor_height,
    width: rect.width / header.sensor_width,
    height: rect.height / header.sensor_height
  };
}

interface CameraFrame extends Live.Frame {
  header: LiveSourceHeader;
  seq: number;
}

/** How far back each channel keeps the arrival times of its frames: the longest time span in the Frames tab. */
export const FRAME_HISTORY_MS = 60_000;
const RATE_WINDOW_MS = 2000;

/**
 * Arrival rate on the client clock, oldest sample first. An empty or expired history is 'stopped'.
 * A recent history with no elapsed time between samples has no rate yet (`null`).
 */
export function frameRate(times: readonly number[], now: number): number | 'stopped' | null {
  const recent = times.filter((at) => at >= now - FRAME_HISTORY_MS);
  if (recent.length === 0) return 'stopped';
  const newest = recent[recent.length - 1];
  // Measure over the last 2 s, or over the newest 3 frames when a slow camera sends fewer.
  const inWindow = recent.length - recent.findIndex((at) => at >= newest - RATE_WINDOW_MS);
  const count = Math.max(inWindow, Math.min(3, recent.length));
  const span = newest - recent[recent.length - count];
  const rate = span > 0 ? ((count - 1) * 1000) / span : null;
  // Frames have stopped after 3 frame intervals with none, but never sooner than 2 s.
  return now - newest > Math.max(RATE_WINDOW_MS, rate ? 3000 / rate : 0) ? 'stopped' : rate;
}

/**
 * Track frame arrivals and page visibility on the same monotonic clock. The page closes its frame socket
 * while hidden, so the Frames tab can distinguish that gap from a gap while watching.
 */
class FrameArrivals {
  times = $state.raw<Record<string, Record<LiveLayer, number[]>>>({});
  /** Each time the page was hidden, as its start and end; the end is null while it is still hidden. */
  hidden = $state.raw<[number, number | null][]>([]);

  clear(): void {
    this.times = {};
    this.hidden = [];
  }

  arrived(camera: string, layer: LiveLayer, at: number): void {
    const layers = this.times[camera] ?? { overview: [], viewport: [] };
    const kept = layers[layer].filter((time) => time >= at - FRAME_HISTORY_MS);
    this.times = { ...this.times, [camera]: { ...layers, [layer]: [...kept, at] } };
  }

  of(camera: string, layer: LiveLayer): number[] {
    return this.times[camera]?.[layer] ?? [];
  }

  hide(at: number): void {
    const kept = this.hidden.filter(([, end]) => end === null || end >= at - FRAME_HISTORY_MS);
    this.hidden = [...kept, [at, null]];
  }

  show(at: number): void {
    this.hidden = this.hidden.map(([start, end]) => [start, end ?? at]);
  }

  /** Whether the page is hidden or has been hidden since the latest arrival. */
  hiddenSince(newest: number | undefined): boolean {
    const last = this.hidden.at(-1);
    return last !== undefined && (last[1] === null || newest === undefined || last[1] > newest);
  }
}

/** The cameras of one open instrument. The active profile can use a subset, even while its planes are still unknown. */
export class AreaImaging implements Live.Source {
  readonly images = new Live.Images<CameraFrame>(() => this.channels);
  /** The window supplies the saved choices and the colors for this instrument. */
  display = $state.raw<{
    for(camera: string): Live.Channel['settings'];
    autoColor(camera: string): string;
    readonly colormaps: Live.Colormaps;
  }>();
  error = $state.raw<Extract<LiveWorkerEvent, { type: 'error' | 'cap-reached' }>>();
  readonly #viewportTimers = new Map<ImagingPlane, number>();
  readonly #order = new FrameOrder((frame) => this.#accept(frame));
  #subscribers = 0;
  #close?: () => void;
  #disposed = false;
  readonly arrivals = new FrameArrivals();

  constructor(
    readonly session: InstrumentSession,
    private readonly topics: Topics,
    private readonly stationId: string
  ) {}

  readonly cameras = $derived.by(() => this.session.devicesOf(AreaCamera));

  /** Camera id to channel and source, in profile order. */
  readonly channels = $derived.by(() => {
    const profile = this.session.activeProfile;
    const entries = profile ? this.session.instrument.state.profile(profile)?.channels : undefined;
    const channels = new Map<string, Live.Channel & { light: string; device: AreaCamera }>();
    const { session } = this;
    const display = this.display;
    for (const [channel, lights] of Object.entries(entries ?? {})) {
      for (const [id, light] of Object.entries(lights)) {
        const device = this.session.device(id, AreaCamera);
        if (device)
          channels.set(id, {
            label: channel,
            light,
            device,
            get active() {
              return session.expectsFrames(id);
            },
            get muted() {
              return session.previewChannels?.includes(id) === false;
            },
            get stops() {
              return display && ['#000000', display.autoColor(id)];
            },
            get colormaps() {
              return display?.colormaps;
            },
            get settings() {
              return display?.for(id);
            }
          });
      }
    }
    return channels;
  });

  get planes(): ImagingPlane[] {
    return this.topics.get<LiveViewInfo>('live')?.planes ?? [];
  }

  channel(id: string): string {
    return this.channels.get(id)?.label ?? id;
  }

  /** Membership, activity and actual frame arrivals are separate facts. */
  expectsFrames(id: string): boolean {
    return this.channels.has(id) && this.session.expectsFrames(id);
  }

  get stage() {
    return this.session.stage.completePosition;
  }

  /** One detail request for the combined area of all readers of this calibrated plane. */
  requestViewport(plane: ImagingPlane, box: ImageBounds | null): void {
    if (!this.#close || !this.planes.includes(plane)) return;
    clearTimeout(this.#viewportTimers.get(plane));
    this.#viewportTimers.set(
      plane,
      window.setTimeout(() => {
        this.#viewportTimers.delete(plane);
        if (!this.planes.includes(plane)) return;
        void this.session
          .command('update_viewport', {
            cameras: Object.keys(plane.pictures),
            box: box && [box.left, box.top, box.width, box.height]
          })
          .catch(() => {
            // A changed plane may reject the old request. The next gesture reports the current plane.
          });
      }, 100)
    );
  }

  /** A reader keeps the frame feed open even while the instrument is idle or the viewer is remounting. */
  subscribe() {
    if (this.#disposed) throw new Error('The instrument session has closed.');
    if (!this.#close) this.#close = untrack(() => this.#open());
    this.#subscribers++;
    let released = false;
    return () => {
      if (released) return;
      released = true;
      if (--this.#subscribers === 0) this.#stop();
    };
  }

  dispose() {
    this.#disposed = true;
    this.#stop();
  }

  #stop() {
    this.#close?.();
    this.#close = undefined;
    for (const timer of this.#viewportTimers.values()) clearTimeout(timer);
    this.#viewportTimers.clear();
    this.#order.clear();
    this.images.clear();
    this.arrivals.clear();
    this.error = undefined;
  }

  #open() {
    const stream = new LiveStream(this.stationId, !document.hidden, (event) => this.#receive(event));
    const visibility = () => {
      if (document.hidden) this.arrivals.hide(performance.now());
      else this.arrivals.show(performance.now());
      stream.setVisible(!document.hidden);
    };
    if (document.hidden) this.arrivals.hide(performance.now());
    document.addEventListener('visibilitychange', visibility);
    let profile = this.session.activeProfile;
    let revision = this.topics.get<LiveViewInfo>('live')?.stream_revision;
    const off = this.topics.onApplied((cursor) => {
      const next = this.topics.get<LiveViewInfo>('live')?.stream_revision;
      const invalidated = profile !== this.session.activeProfile || next !== revision;
      if (invalidated) {
        this.images.clear();
        profile = this.session.activeProfile;
        revision = next;
      }
      this.#order.advance(cursor, invalidated);
    });
    return () => {
      off();
      document.removeEventListener('visibilitychange', visibility);
      stream.dispose();
    };
  }

  #receive(event: LiveWorkerEvent) {
    switch (event.type) {
      case 'full':
        this.error = undefined;
        this.#order.clear();
        this.images.clear();
        break;
      case 'removed':
        this.#order.remove(event.camera, event.layer);
        this.images.remove(event.camera, event.layer === 'viewport' ? 'detail' : 'overview');
        break;
      case 'frame':
        this.error = undefined;
        this.#order.push(event.frame);
        break;
      default:
        this.error = event;
    }
  }

  #accept(frame: DecodedLiveFrame) {
    const { camera: id, source, layer, seq } = frame;
    if (!this.channels.has(id) || source.camera_id !== id || source.layer !== layer) return;
    const target = layer === 'viewport' ? 'detail' : 'overview';
    const image = this.images.get(id);
    const kept = image[target];
    if (kept && kept.seq >= seq) return;
    const other = target === 'detail' ? image.overview : image.detail;
    if (other && other.source !== source.source_stream_id && other.seq > seq) return;
    this.arrivals.arrived(id, layer, performance.now());
    this.images.push({
      id,
      layer: target,
      seq,
      header: source,
      source: source.source_stream_id,
      width: source.width,
      height: source.height,
      sensorWidth: source.sensor_width,
      validBits: source.valid_bits,
      region: frameRegion(source),
      pixels: frame.shuffled,
      histogram: frame.histogram,
      position: frame.position
    });
  }
}
