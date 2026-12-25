import type { LiveWorkerCommand, LiveWorkerEvent } from './frames';
import { feedSocketUrl } from './socket';

/** One frame socket and decoder. The owning view controls when the worker should receive frames. */
export class LiveStream {
  readonly #worker: Worker;

  constructor(stationId: string, visible: boolean, receive: (event: LiveWorkerEvent) => void) {
    this.#worker = new Worker(new URL('./stream.worker.ts', import.meta.url), { type: 'module' });
    this.#worker.onmessage = (event: MessageEvent<LiveWorkerEvent>) => receive(event.data);
    this.#worker.onerror = (event) =>
      receive({ type: 'error', message: event.message || 'The live frame decoder failed.' });
    this.#post({ type: 'configure', websocketUrl: feedSocketUrl(stationId, 'frames'), visible });
  }

  setVisible(visible: boolean): void {
    this.#post({ type: 'visibility', visible });
  }

  dispose(): void {
    this.#worker.onmessage = null;
    this.#worker.onerror = null;
    this.#post({ type: 'close' });
    this.#worker.terminate();
  }

  #post(command: LiveWorkerCommand): void {
    this.#worker.postMessage(command);
  }
}
