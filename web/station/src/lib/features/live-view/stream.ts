import type { DecodedLiveFrame, LiveWorkerCommand, LiveWorkerEvent } from './protocol';

/** The frame socket and its decoder, in a worker. The socket closes while the page is hidden. */
export class LiveStream {
  readonly #worker: Worker;
  readonly #onVisibility: () => void;

  constructor(
    websocketUrl: string,
    onFrame: (frame: DecodedLiveFrame) => void,
    onError: (message: string | null) => void
  ) {
    this.#worker = new Worker(new URL('./stream.worker.ts', import.meta.url), { type: 'module' });
    this.#worker.onmessage = (event: MessageEvent<LiveWorkerEvent>) => {
      if (event.data.type === 'frame') {
        onError(null);
        onFrame(event.data.frame);
      } else onError(event.data.message);
    };
    this.#worker.onerror = (event) => onError(event.message || 'The live frame decoder failed.');
    this.#onVisibility = () => this.#post({ type: 'visibility', visible: !document.hidden });
    document.addEventListener('visibilitychange', this.#onVisibility);
    this.#post({ type: 'configure', websocketUrl, visible: !document.hidden });
  }

  /** Drops the frames that wait to be decoded. */
  flush(): void {
    this.#post({ type: 'flush' });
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
