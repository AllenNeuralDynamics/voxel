import { Unpackr } from 'msgpackr';

import type { XYZ } from '@voxel/viewer/geometry';

import type { FeedMessage } from './feed.svelte';

export type StateCursor = FeedMessage<unknown>['cursor'];

export type LiveLayer = 'overview' | 'viewport';

export type StagePosition = XYZ;

export interface SourceRectPx {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** The camera's header of 1 VXSF frame. `sensor_width` and `sensor_height` are the camera's whole read-out frame. */
export interface LiveSourceHeader {
  source_schema_version: 1;
  camera_id: string;
  source_stream_id: string;
  layer: LiveLayer;
  frame_idx: number;
  captured_at_unix_us: number | null;
  width: number;
  height: number;
  sensor_width: number;
  sensor_height: number;
  source_rect_px: SourceRectPx;
  valid_bits: 8 | 10 | 12 | 14 | 16;
  encoding: typeof LivePacket.ENCODING;
  uncompressed_byte_length: number;
}

/** 1 frame of a VXFP packet, its pixels still compressed. `seq` is the packet's place in the feed. */
export interface LiveFrame {
  camera: string;
  state: StateCursor;
  layer: LiveLayer;
  seq: number;
  position: StagePosition | null;
  source: LiveSourceHeader;
  payload: Uint8Array;
}

/** The pixels as 2 planes, the low bytes then the high bytes. `histogram` comes a few times a second, on overviews. */
export interface DecodedLiveFrame extends Omit<LiveFrame, 'payload'> {
  shuffled: ArrayBuffer;
  histogram: number[] | null;
}

export type LiveWorkerCommand =
  | { type: 'configure'; websocketUrl: string; visible: boolean }
  | { type: 'visibility'; visible: boolean }
  | { type: 'close' };

/** `full` starts the page over: it drops every image, and the frames of that message follow. */
export type LiveWorkerEvent =
  | { type: 'frame'; frame: DecodedLiveFrame }
  | { type: 'removed'; camera: string; layer: LiveLayer }
  | { type: 'full' }
  | { type: 'cap-reached' }
  | { type: 'error'; message: string };

interface PacketHeader {
  cursor: { stream_id: string; seq: number };
  full: boolean;
  topics: Record<string, { state: StateCursor; position_um: StagePosition | null; frame_byte_length: number } | null>;
}

/** Reads the feed's VXFP packets and the camera's VXSF frames in them, without opening the pixels. */
export class LivePacket {
  static readonly ENCODING = 'u16-zstd-byte-shuffle-v1' as const;
  static readonly #PREFIX_BYTES = 9;
  static readonly #MAX_HEADER_BYTES = 64 * 1024;
  static readonly #TOPIC = /\.frames\.([^.]+)\.(overview|viewport)$/;
  static readonly #decoder = new Unpackr({ useRecords: false, int64AsType: 'number' });

  /**
   * Each frame of the packet, and each camera layer it removes. A full packet holds every frame there is. Raises an
   * error when the packet or a frame in it is malformed.
   */
  static parse(data: ArrayBuffer): {
    full: boolean;
    seq: number;
    frames: LiveFrame[];
    removed: { camera: string; layer: LiveLayer }[];
  } {
    const packet = new Uint8Array(data);
    const bodyStart = LivePacket.#prefix(packet, 'VXFP');
    const header = LivePacket.#header<PacketHeader>(packet.subarray(LivePacket.#PREFIX_BYTES, bodyStart), 'VXFP');
    const frames: LiveFrame[] = [];
    const removed: { camera: string; layer: LiveLayer }[] = [];
    let at = bodyStart;
    for (const [topic, info] of Object.entries(header.topics)) {
      const match = LivePacket.#TOPIC.exec(topic);
      if (info === null) {
        if (match) removed.push({ camera: match[1], layer: match[2] as LiveLayer });
        continue;
      }
      const end = at + info.frame_byte_length;
      if (end > packet.byteLength) throw new Error(`The VXFP packet is cut short in ${topic}.`);
      const frame = packet.subarray(at, end);
      at = end;
      if (!match) continue;
      const payloadStart = LivePacket.#prefix(frame, 'VXSF');
      const source = LivePacket.#header<LiveSourceHeader>(
        frame.subarray(LivePacket.#PREFIX_BYTES, payloadStart),
        'VXSF'
      );
      LivePacket.#check(source);
      frames.push({
        camera: match[1],
        layer: match[2] as LiveLayer,
        seq: header.cursor.seq,
        state: info.state,
        position: info.position_um,
        source,
        payload: frame.subarray(payloadStart)
      });
    }
    return { full: header.full, seq: header.cursor.seq, frames, removed };
  }

  /** Where the body starts, after the magic, the version 1 and the header's length. */
  static #prefix(packet: Uint8Array, magic: string): number {
    if (packet.byteLength < LivePacket.#PREFIX_BYTES) throw new Error(`The ${magic} packet is cut short.`);
    const found = String.fromCharCode(packet[0], packet[1], packet[2], packet[3]);
    if (found !== magic) throw new Error(`Expected a ${magic} packet, not ${found}.`);
    if (packet[4] !== 1) throw new Error(`The ${magic} framing version ${packet[4]} is not supported.`);
    const length = new DataView(packet.buffer, packet.byteOffset, packet.byteLength).getUint32(5, false);
    if (length <= 0 || length > LivePacket.#MAX_HEADER_BYTES) throw new Error(`The ${magic} header length is wrong.`);
    const bodyStart = LivePacket.#PREFIX_BYTES + length;
    if (bodyStart > packet.byteLength) throw new Error(`The ${magic} packet is cut short.`);
    return bodyStart;
  }

  static #header<T>(bytes: Uint8Array, magic: string): T {
    const value: unknown = LivePacket.#decoder.unpack(bytes);
    if (typeof value !== 'object' || value === null || Array.isArray(value)) {
      throw new Error(`The ${magic} header is not a map.`);
    }
    return value as T;
  }

  static #check(source: LiveSourceHeader): void {
    if (source.source_schema_version !== 1) throw new Error('The live frame schema version is not supported.');
    if (source.encoding !== LivePacket.ENCODING)
      throw new Error(`The live encoding ${source.encoding} is not supported.`);
    if (source.uncompressed_byte_length !== source.width * source.height * 2) {
      throw new Error('The live frame size does not match its width and height.');
    }
    const rect = source.source_rect_px;
    if (rect.x + rect.width > source.sensor_width || rect.y + rect.height > source.sensor_height) {
      throw new Error('The live frame reaches outside its sensor.');
    }
  }
}
