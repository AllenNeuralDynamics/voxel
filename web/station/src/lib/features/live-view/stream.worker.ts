/// <reference lib="webworker" />

import { CAP_REACHED_MESSAGE, feedCloseCause } from '$lib/core/feed-socket';

import {
  type DecodedLiveFrame,
  type LiveFrame,
  LivePacket,
  type LiveWorkerCommand,
  type LiveWorkerEvent
} from './protocol';

const scope = self as DedicatedWorkerGlobalScope;
const HISTOGRAM_BINS = 1024;
const MAX_HISTOGRAM_SAMPLES = 256 * 1024;
const HISTOGRAM_INTERVAL_MS = 250;

let websocketUrl = '';
let visible = true;
let closed = false;
let socket: WebSocket | null = null;
let reconnectTimer: number | null = null;
let reconnectAttempt = 0;
let draining = false;
let nativeZstd: boolean | null = null;
let wasm: Promise<typeof import('@bokuweb/zstd-wasm')> | null = null;

// Only the newest frame of each camera and layer waits to be decoded. `latestSeen` is the newest message that gave or
// removed it, and `generation` goes up at each full message, so a frame decoded meanwhile is dropped.
const pending = new Map<string, LiveFrame>();
const latestSeen = new Map<string, number>();
let generation = 0;
const histogramTimes = new Map<string, number>();

function post(event: LiveWorkerEvent, transfer: Transferable[] = []): void {
  scope.postMessage(event, transfer);
}

function reset(): void {
  pending.clear();
  latestSeen.clear();
  histogramTimes.clear();
}

function closeSocket(): void {
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (!socket) return;
  socket.onmessage = null;
  socket.onclose = null;
  socket.close();
  socket = null;
}

function scheduleReconnect(): void {
  if (closed || !visible || !websocketUrl || reconnectTimer !== null) return;
  const delay = Math.min(5000, 250 * 2 ** reconnectAttempt++);
  reconnectTimer = scope.setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delay);
}

function connect(): void {
  if (closed || !visible || !websocketUrl || socket) return;
  const next = new WebSocket(websocketUrl);
  next.binaryType = 'arraybuffer';
  socket = next;
  // A reconnect can reach a different publisher. Its sequence numbers are independent.
  next.onopen = () => {
    reconnectAttempt = 0;
    latestSeen.clear();
  };
  next.onmessage = (event) => {
    try {
      if (!(event.data instanceof ArrayBuffer)) throw new Error('The frame feed sent text.');
      const packet = LivePacket.parse(event.data);
      if (packet.full) {
        reset();
        generation++;
        post({ type: 'full' });
      }
      for (const { camera, layer } of packet.removed) {
        const key = `${camera}:${layer}`;
        if (packet.seq <= (latestSeen.get(key) ?? -1)) continue;
        latestSeen.set(key, packet.seq);
        pending.delete(key);
        post({ type: 'removed', camera, layer });
      }
      for (const frame of packet.frames) {
        const key = `${frame.camera}:${frame.layer}`;
        if (frame.seq <= (latestSeen.get(key) ?? -1)) continue;
        latestSeen.set(key, frame.seq);
        pending.set(key, frame);
      }
      void drain();
    } catch (error) {
      post({ type: 'error', message: error instanceof Error ? error.message : String(error) });
    }
  };
  next.onclose = (event) => {
    if (socket === next) socket = null;
    if (feedCloseCause(event) === 'cap-reached') post({ type: 'error', message: CAP_REACHED_MESSAGE });
    scheduleReconnect();
  };
}

function hasNativeZstd(): boolean {
  if (nativeZstd !== null) return nativeZstd;
  try {
    new DecompressionStream('zstd' as never);
    nativeZstd = true;
  } catch {
    nativeZstd = false;
  }
  return nativeZstd;
}

async function decompress(payload: Uint8Array): Promise<ArrayBuffer> {
  if (!hasNativeZstd()) {
    wasm ??= import('@bokuweb/zstd-wasm').then(async (module) => {
      await module.init();
      return module;
    });
    const decompressed = (await wasm).decompress(payload);
    const copy = new Uint8Array(decompressed.byteLength);
    copy.set(decompressed);
    return copy.buffer;
  }
  const input = new Uint8Array(payload.byteLength);
  input.set(payload);
  const stream = new Blob([input.buffer]).stream().pipeThrough(new DecompressionStream('zstd' as never));
  return await new Response(stream).arrayBuffer();
}

/** Counts over the camera's whole range in `HISTOGRAM_BINS` bins, from a sample of at most `MAX_HISTOGRAM_SAMPLES`. */
function histogramFor(frame: LiveFrame, shuffled: ArrayBuffer): number[] | null {
  if (frame.layer !== 'overview') return null;
  const now = performance.now();
  const last = histogramTimes.get(frame.camera);
  if (last !== undefined && now - last < HISTOGRAM_INTERVAL_MS) return null;
  histogramTimes.set(frame.camera, now);

  const pixels = frame.source.width * frame.source.height;
  const bytes = new Uint8Array(shuffled);
  const stride = Math.max(1, Math.ceil(pixels / MAX_HISTOGRAM_SAMPLES));
  const range = 2 ** frame.source.valid_bits;
  const histogram = Array<number>(HISTOGRAM_BINS).fill(0);
  for (let index = 0; index < pixels; index += stride) {
    const value = bytes[index] | (bytes[pixels + index] << 8);
    histogram[Math.min(HISTOGRAM_BINS - 1, Math.floor((value * HISTOGRAM_BINS) / range))]++;
  }
  return histogram;
}

async function drain(): Promise<void> {
  if (draining) return;
  draining = true;
  try {
    while (pending.size > 0) {
      const [key, frame] = pending.entries().next().value as [string, LiveFrame];
      pending.delete(key);
      const decoding = generation;
      const shuffled = await decompress(frame.payload);
      if (shuffled.byteLength !== frame.source.uncompressed_byte_length) {
        throw new Error(
          `A live frame decoded to ${shuffled.byteLength} bytes, not ${frame.source.uncompressed_byte_length}.`
        );
      }
      // A newer message gave or removed this layer, or started over, while this frame was decoded.
      if (decoding !== generation || (latestSeen.get(key) ?? -1) > frame.seq) continue;
      const { payload: _, ...rest } = frame;
      const decoded: DecodedLiveFrame = { ...rest, shuffled, histogram: histogramFor(frame, shuffled) };
      post({ type: 'frame', frame: decoded }, [shuffled]);
    }
  } catch (error) {
    post({ type: 'error', message: error instanceof Error ? error.message : String(error) });
  } finally {
    draining = false;
    if (pending.size > 0) void drain();
  }
}

scope.onmessage = (event: MessageEvent<LiveWorkerCommand>) => {
  const command = event.data;
  switch (command.type) {
    case 'configure':
      websocketUrl = command.websocketUrl;
      visible = command.visible;
      closed = false;
      reset();
      if (visible) connect();
      break;
    case 'visibility':
      visible = command.visible;
      if (visible) connect();
      else {
        pending.clear();
        latestSeen.clear();
        closeSocket();
      }
      break;
    case 'close':
      closed = true;
      reset();
      closeSocket();
      scope.close();
      break;
  }
};
