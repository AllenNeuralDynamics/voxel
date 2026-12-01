import type { DecodedLiveFrame, LiveLayer, LiveWorkerCommand, LiveWorkerEvent } from './protocol';

/** The frame socket and its decoder, in a worker. The socket closes while the page is hidden. */
export class LiveStream {
  readonly #worker: Worker;
  readonly #onVisibility: () => void;

  constructor(
    websocketUrl: string,
    onFrame: (frame: DecodedLiveFrame) => void,
    onError: (message: string | null) => void,
    onRemoved: (camera: string, layer: LiveLayer) => void,
    onFull: () => void
  ) {
    this.#worker = new Worker(new URL('./stream.worker.ts', import.meta.url), { type: 'module' });
    this.#worker.onmessage = (event: MessageEvent<LiveWorkerEvent>) => {
      const data = event.data;
      if (data.type === 'frame') {
        onError(null);
        onFrame(data.frame);
      } else if (data.type === 'removed') onRemoved(data.camera, data.layer);
      else if (data.type === 'full') onFull();
      else onError(data.message);
    };
    this.#worker.onerror = (event) => onError(event.message || 'The live frame decoder failed.');
    this.#onVisibility = () => this.#post({ type: 'visibility', visible: !document.hidden });
    document.addEventListener('visibilitychange', this.#onVisibility);
    this.#post({ type: 'configure', websocketUrl, visible: !document.hidden });
  }

  dispose(): void {
    document.removeEventListener('visibilitychange', this.#onVisibility);
    this.#post({ type: 'close' });
    this.#worker.terminate();
  }

  #post(command: LiveWorkerCommand): void {
    this.#worker.postMessage(command);
  }
}
