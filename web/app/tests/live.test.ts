import assert from 'node:assert/strict';
import test from 'node:test';

import { FrameOrder } from '../src/lib/api/feed/frame-order.ts';
import { LivePacket, type DecodedLiveFrame } from '../src/lib/api/feed/frames.ts';
import { Topics } from '../src/lib/api/feed/topics.svelte.ts';

const cursor = (seq: number) => ({ stream_id: 'station', seq });
function frame(seq: number, state: number): DecodedLiveFrame {
  return {
    camera: 'camera',
    layer: 'overview',
    seq,
    state: cursor(state),
    position: null,
    source: {
      source_schema_version: 1,
      camera_id: 'camera',
      source_stream_id: 'one',
      layer: 'overview',
      frame_idx: seq,
      captured_at_unix_us: null,
      width: 1,
      height: 1,
      sensor_width: 1,
      sensor_height: 1,
      source_rect_px: { x: 0, y: 0, width: 1, height: 1 },
      valid_bits: 16,
      encoding: LivePacket.ENCODING,
      uncompressed_byte_length: 2
    },
    shuffled: new ArrayBuffer(2),
    histogram: null
  };
}

test('a frame waits for the profile that produced it and an old decode cannot replace it', () => {
  const topics = new Topics();
  const camera = topics.scope('station').scope('camera');
  const publish = (seq: number, label: string) =>
    topics.apply({
      full: false,
      cursor: cursor(seq),
      sent_at_unix_us: 0,
      topics: { 'station.camera.label': label }
    });
  publish(9, 'GFP');
  let profile = camera.get('label');
  const shown: unknown[] = [];
  const order = new FrameOrder((image) => shown.push([profile, image.seq]));
  const off = camera.onApplied((state) => {
    const changed = profile !== camera.get('label');
    profile = camera.get('label');
    order.advance(state, changed);
  });
  order.push(frame(1, 2)); // Retained after Stop when opening Live.
  order.push(frame(2, 11));
  order.push(frame(3, 12));
  publish(11, 'DAPI');
  order.push(frame(4, 10));
  assert.deepEqual(shown, [['GFP', 1]]);
  publish(12, 'DAPI');
  assert.deepEqual(shown, [
    ['GFP', 1],
    ['DAPI', 3]
  ]);
  off();
  publish(13, 'RFP');
  assert.equal(profile, 'DAPI');
});

test('removals and snapshots cancel queued layers and a different publisher cannot reuse the cursor', () => {
  const shown: number[] = [];
  const order = new FrameOrder((image) => shown.push(image.seq));
  order.advance(cursor(5), false);
  order.push(frame(1, 6));
  order.remove('camera', 'overview');
  order.advance(cursor(6), false);
  order.push(frame(2, 7));
  order.clear();
  order.advance(cursor(7), false);
  order.advance({ stream_id: 'other', seq: 8 }, true);
  order.push(frame(3, 7));
  order.push({ ...frame(4, 7), state: { stream_id: 'other', seq: 3 } });
  assert.deepEqual(shown, [4]);
});
