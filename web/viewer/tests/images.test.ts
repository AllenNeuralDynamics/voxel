import assert from 'node:assert/strict';
import { test } from 'node:test';

import { Images, type Frame, type Settings } from '../src/live/images.ts';
import { magnification, project, rulerLabel, toolShortcut, type Ruler } from '../src/live/inspection.ts';
import {
  autoColumns,
  cameraIds,
  geometryKey,
  pictureAtStage,
  pixelPlane,
  viewportRequest
} from '../src/live/source.ts';

const frame: Frame = {
  id: 'A',
  source: 'first',
  layer: 'overview',
  width: 2,
  height: 1,
  validBits: 8,
  region: { left: 0, top: 0, width: 1, height: 1 },
  histogram: [1, 0, 0, 1],
  position: { x: 20, y: 10, z: 0 },
  pixels: new ArrayBuffer(4)
};
const detail: Frame = { ...frame, layer: 'detail', histogram: null, pixels: new ArrayBuffer(4) };

test('attaching a reader replays only the current layers, including stopped images, without copying them', () => {
  const images = new Images();
  const received = new Map<string, Frame>();
  const sink = {
    upload(value: Frame) {
      received.set(value.layer, value);
    },
    remove(_id: string, layer: Frame['layer']) {
      received.delete(layer);
    },
    clear() {
      received.clear();
    }
  };
  images.push(frame);
  images.push(detail);
  const latest = { ...frame, pixels: new ArrayBuffer(4), histogram: null };
  images.push(latest);
  const off = images.connect(sink);
  assert.equal(received.get('overview')?.pixels, latest.pixels);
  assert.equal(received.get('detail'), detail);
  assert.equal(images.get('A').histogram, frame.histogram);
  off();
  received.clear();
  images.remove('A', 'detail');
  images.push(frame);
  assert.equal(received.size, 0);
  images.connect(sink);
  assert.deepEqual([...received.values()], [frame]);
  images.clear();
  assert.equal(received.size, 0);
  assert.equal(images.get('A').available, false);
  assert.equal(images.get('A').histogram, undefined);
});

test('a new stream cannot inherit a stale crop or histogram, even when detail arrives first', () => {
  const images = new Images();
  const image = images.get('A');
  images.push(frame);
  images.push(detail);
  images.push({ ...detail, source: 'second' });
  assert.equal(image.overview, undefined);
  assert.equal(image.histogram, undefined);
  images.push({ ...frame, source: 'second' });
  assert.equal(image.detail?.source, 'second');
  images.push({ ...frame, source: 'third', histogram: null });
  assert.equal(image.detail, undefined);
  assert.equal(image.histogram, undefined);
});

test('profiles with the same channel label keep separate editors and display settings', () => {
  let key = 'first';
  const saved = new Map<string, Settings>();
  const images = new Images(
    () =>
      new Map([
        [
          'A',
          {
            label: 'GFP',
            settings: { key, get: () => saved.get(key) ?? {}, set: (value: Settings) => saved.set(key, value) }
          }
        ]
      ])
  );
  const camera = images.get('A');
  images.push(frame);
  assert.deepEqual(camera.levels, [64, 255]);
  assert.equal(saved.size, 0);
  const editor = camera.channelKey;
  images.push({ ...frame, histogram: [1, 2, 3, 4] });
  assert.equal(camera.channelKey, editor);
  camera.setLevels([15, 125]);
  camera.setRange([2, 177]);
  camera.setColormap('viridis');
  images.clear();
  key = 'second';
  assert.notEqual(camera.channelKey, editor);
  assert.equal(camera.settings.colormap, undefined);
  assert.equal(camera.available, false);
  images.push({ ...frame, source: 'second', validBits: 12, histogram: null });
  assert.deepEqual(camera.range, [0, 4095]);
  camera.setLevels([5000, 6000]);
  assert.deepEqual(camera.levels, [4094, 4095]);
  key = 'first';
  assert.equal(camera.channelKey, editor);
  assert.equal(camera.settings.colormap, 'viridis');
  assert.deepEqual(camera.levels, [15, 125]);
  assert.deepEqual(camera.range, [2, 177]);
});

test('the settings dot can configure a channel before the first frame reveals the sensor range', () => {
  let settings: Settings = {};
  const channel = { settings: { get: () => settings, set: (next: Settings) => (settings = next) } };
  const images = new Images(() => new Map([['A', channel]]));
  const image = images.get('A');
  image.setAutoLevels({ ...image.autoLevels, black: 2, floor: 80 });
  image.setRange([12, 3000]);
  image.setColormap('red');
  assert.equal(image.available, false);

  images.push(frame);
  const viewer = images.get('A');
  assert.deepEqual(viewer.autoLevels, { black: 2, white: 99.99, floor: 80, ceiling: 255 });
  assert.deepEqual(viewer.levels, [80, 255]);
  assert.deepEqual(viewer.range, [12, 255]);
  viewer.setRange();
  viewer.setAutoLevels({ ...viewer.autoLevels, ceiling: 200 });
  assert.equal(image.settings.window, undefined);
  assert.equal(image.settings.colormap, 'red');
  assert.deepEqual(image.levels, [80, 200]);
});

test('a colormap follows the channel settings and a deleted map falls back to the automatic stops', () => {
  const green = ['#000000', '#00ff00'];
  const red = ['#000000', '#ff0000'];
  const maps = new Map([['red', red]]);
  const colormaps = {
    shownGroups: [],
    all: [],
    has: (id: string) => maps.has(id),
    name: (id: string) => id,
    stops: (id: string) => maps.get(id)!
  };
  const images = new Images(() => new Map([['A', { stops: green, colormaps }]]));
  const image = images.get('A');
  image.setRange([2, 400]);
  image.setColormap('red');
  image.setLevels([5, 300]);
  assert.deepEqual(image.stops, red);
  assert.deepEqual(image.automaticStops, green);
  maps.clear();
  assert.deepEqual(image.stops, green);
  assert.equal(image.colormap, undefined);
  image.setColormap();
  assert.deepEqual(image.range, [2, 400]);
  assert.deepEqual(image.levels, [5, 300]);
  assert.equal(image.settings.colormap, undefined);
});

test('Live recognizes Pan and Measure without taking browser shortcuts or composing text', () => {
  assert.equal(toolShortcut({ key: 'p' }), 'pan');
  assert.equal(toolShortcut({ key: 'M' }), 'measure');
  assert.equal(toolShortcut({ key: 'o' }), undefined);
  assert.equal(toolShortcut({ key: 'p', ctrlKey: true }), undefined);
  assert.equal(toolShortcut({ key: 'p', metaKey: true }), undefined);
  assert.equal(toolShortcut({ key: 'm', altKey: true }), undefined);
  assert.equal(toolShortcut({ key: 'm', isComposing: true }), undefined);
  assert.equal(toolShortcut({ key: 'm', repeat: true }), undefined);
});

test('ruler endpoints follow the plane through zoom and pan, independent of the display scale', () => {
  const line: Ruler = [
    [-1, 2],
    [2, 6]
  ];
  assert.equal(rulerLabel(line, true), '5 µm');
  assert.equal(rulerLabel(line, false), '5 px');
  const box = { left: -4, top: 1, width: 20, height: 40 };
  assert.deepEqual(
    line.map((p) => project(p, box, 0.5)),
    [
      [6, 2],
      [12, 10]
    ]
  );
  assert.deepEqual(project(line[0], { ...box, left: -5 }, 0.25), [16, 4]);
});

test('actual pixels uses the full sensor edge including rotations and display density', () => {
  assert.equal(magnification([0, -1000], 2000, 1, 2), 1);
  assert.equal(magnification([-300, 400], 1000, 1, 1), 0.5);
});

test('layout tracks active cameras separately from frozen images and keeps the physical plane', () => {
  const channel = { active: true };
  const images = new Images(
    () =>
      new Map([
        ['B', { active: false }],
        ['A', channel]
      ])
  );
  images.push(frame);
  images.push({ ...frame, id: 'B' });
  const plane = pixelPlane(images);
  assert.deepEqual(cameraIds(plane, images, 'overlay'), ['B', 'A']);
  assert.deepEqual(cameraIds(plane, images, 'split'), ['A']);
  const source = { images, stage: { x: 19, y: 8, z: 0 } };
  assert.equal(pictureAtStage(source, plane, 'A'), plane.pictures.A);
  channel.active = false;
  assert.deepEqual(pictureAtStage(source, plane, 'A').corner, [1, 2]);
  assert.deepEqual(cameraIds(plane, images, 'split'), ['B', 'A']);
  assert.equal(autoColumns([1, 1], 800, 400), 2);
  assert.equal(autoColumns([1, 1], 400, 800), 1);
});

test('Split filters activity per plane, including a plane containing only frozen cameras', () => {
  const images = new Images(
    () =>
      new Map([
        ['A', { active: true }],
        ['B', { active: false }],
        ['C', { active: false }]
      ])
  );
  for (const id of ['A', 'B', 'C']) images.push({ ...frame, id });
  const plane = pixelPlane(images);
  const { A, B, C } = plane.pictures;
  assert.deepEqual(cameraIds({ ...plane, pictures: { A, B } }, images, 'split'), ['A']);
  assert.deepEqual(cameraIds({ ...plane, pictures: { C } }, images, 'split'), ['C']);
  assert.deepEqual(cameraIds({ ...plane, pictures: { A, B } }, images, 'overlay'), ['A', 'B']);
});
test('reordering feed keys preserves calibration identity, changing a camera transform resets it', () => {
  const images = new Images();
  for (const id of ['A', 'B']) images.push({ ...frame, id });
  const plane = pixelPlane(images);
  const { A, B } = plane.pictures;
  const key = geometryKey(plane);
  assert.equal(key, geometryKey({ ...structuredClone(plane), pictures: { B, A } }));
  assert.notEqual(key, geometryKey({ ...plane, pictures: { A } }));
  assert.notEqual(key, geometryKey({ ...plane, pictures: { A, B: { ...B, corner: [20, 30] } } }));
});

test('separate viewers share a detail crop until the last zoomed reader leaves', () => {
  const images = new Images();
  images.push(frame);
  const plane = pixelPlane(images);
  const requests: unknown[] = [];
  const source = {
    images,
    requestViewport(_plane: typeof plane, box: unknown) {
      requests.push(box);
    }
  };
  const left = viewportRequest(source, plane);
  const right = viewportRequest(source, plane);
  left(null);
  left(frame.region);
  const other = { ...frame.region, left: 4 };
  right(other);
  left(null);
  right(null);
  right(null);
  assert.deepEqual(requests, [frame.region, { ...frame.region, width: 5 }, other, null]);
});
