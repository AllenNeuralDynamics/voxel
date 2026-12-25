import type { DecodedLiveFrame, LiveLayer, StateCursor } from './frames';

/**
 * The state and frame sockets advance independently. A new image may arrive before its camera
 * configuration. Keep only the newest waiting layer, and never relabel an older frame after a reset.
 */
export class FrameOrder {
  #cursor?: StateCursor;
  #since = 0;
  readonly #waiting = new Map<string, DecodedLiveFrame>();
  readonly #accept: (frame: DecodedLiveFrame) => void;

  constructor(accept: (frame: DecodedLiveFrame) => void) {
    this.#accept = accept;
  }

  advance(cursor: StateCursor, invalidated: boolean) {
    // A first snapshot can include a stopped image published before the reader connected.
    if (this.#cursor && this.#cursor.stream_id !== cursor.stream_id) this.#since = 0;
    else if (invalidated) this.#since = cursor.seq;
    this.#cursor = cursor;
    for (const [key, frame] of this.#waiting) {
      if (frame.state.stream_id === cursor.stream_id && frame.state.seq > cursor.seq) continue;
      this.#waiting.delete(key);
      this.push(frame);
    }
  }

  push(frame: DecodedLiveFrame) {
    const { state } = frame;
    if (!this.#cursor || state.stream_id !== this.#cursor.stream_id || state.seq < this.#since) return;
    if (state.seq > this.#cursor.seq) {
      this.#waiting.set(frame.camera + ':' + frame.layer, frame);
    } else {
      this.remove(frame.camera, frame.layer);
      this.#accept(frame);
    }
  }

  remove(camera: string, layer: LiveLayer) {
    this.#waiting.delete(camera + ':' + layer);
  }

  clear() {
    this.#waiting.clear();
  }
}
