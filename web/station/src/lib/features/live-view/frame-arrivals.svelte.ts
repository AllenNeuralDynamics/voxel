import { FRAME_HISTORY_MS } from './arrivals';
import type { LiveLayer } from './protocol';

/**
 * Track frame arrivals and page visibility on the same monotonic clock. The page closes its frame socket
 * while hidden, so the Frames tab can distinguish that gap from a gap while watching.
 */
export class FrameArrivals {
  times = $state.raw<Record<string, Record<LiveLayer, number[]>>>({});
  /** Each time the page was hidden, as its start and end; the end is null while it is still hidden. */
  hidden = $state.raw<[number, number | null][]>([]);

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
