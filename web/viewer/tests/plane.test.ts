import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  clampCenter,
  imageAtStage,
  imageExtent,
  imageRect,
  regionCovers,
  specimenPosition,
  unionBounds,
  zoomCenter,
  type ImagingPlane,
  type ImagePlacement
} from '../src/geometry/plane.ts';

test('the plane has a usable extent before and after fitting mirrored and rotated pictures', () => {
  const empty = imageExtent([]);
  assert.ok(Number.isFinite(empty.width) && empty.width > 0);
  assert.ok(Number.isFinite(empty.height) && empty.height > 0);
  const shared = imageExtent([
    { corner: [500, -400], width: [-1000, 0], height: [0, 800] },
    { corner: [600, -200], width: [-20, 450], height: [-100, -10] }
  ]);
  assert.deepEqual(shared, { left: -500, top: -400, width: 1100, height: 800 });
});

const tilted: ImagingPlane = {
  right: { x: 0, y: 1, z: 0 },
  down: { x: -0.6, y: 0, z: 0.8 },
  pictures: { camera: { corner: [12, 5], width: [-8, 0], height: [0, 10] } }
};

test('the live cursor and Plan rectangle agree at both ends of a mirrored, tilted detector', () => {
  const stage = { x: 50, y: 10, z: -3 };
  const {
    center,
    edges: [width, height]
  } = imageRect(tilted, tilted.pictures.camera);
  assert.deepEqual(center, [-6, 8, 8]);
  const corner = (sign: number) => center.map((c, i) => c + (sign * (width[i] + height[i])) / 2);
  assert.deepEqual(corner(-1), [-3, 12, 4]);
  assert.deepEqual(corner(1), [-9, 4, 12]);
  assert.deepEqual(specimenPosition(tilted, [12, 5], stage), { x: 47, y: 22, z: 1 });
  assert.deepEqual(specimenPosition(tilted, [4, 15], stage), { x: 41, y: 14, z: 9 });
});

test('an in-plane stage move keeps frozen pixels fixed in specimen space', () => {
  const taken = { x: 10, y: 20, z: 30 };
  const now = { x: 7, y: 22, z: 34 };
  const picture = tilted.pictures.camera;
  const frozen = imageAtStage(tilted, picture, taken, now);
  assert.deepEqual(picture.corner, [12, 5]);
  assert.deepEqual(frozen.corner, [10, 0]);
  assert.deepEqual(specimenPosition(tilted, frozen.corner, now), specimenPosition(tilted, picture.corner, taken));
});

test('a rotated detail crop must cover the visible image, including its mirrored edge', () => {
  const picture: ImagePlacement = { corner: [100, 80], width: [0, -80], height: [-100, 0] };
  const box = { left: 50, top: -10, width: 25, height: 30 };
  const crop = { left: 0.75, top: 0.25, width: 0.25, height: 0.25 };
  assert.ok(regionCovers(crop, picture, box));
  assert.ok(!regionCovers({ ...crop, width: 0.24 }, picture, box));
  assert.ok(!regionCovers({ ...crop, top: 0.26 }, picture, box));
  assert.ok(!regionCovers(crop, { ...picture, width: [0, 0] }, box));
});

test('panning to the edge respects the offset of the calibrated picture', () => {
  assert.deepEqual(clampCenter([20, -10], imageExtent([tilted.pictures.camera])), [12, 5]);
});

test('a zoom followed by its inverse keeps the cursor anchored', () => {
  const center: [number, number] = [40, 0];
  const anchor: [number, number] = [-20, 4];
  assert.deepEqual(zoomCenter(anchor, center, 2), [10, 2]);
  assert.deepEqual(zoomCenter(anchor, zoomCenter(anchor, center, 2), 0.5), center);
});

test('linked panels request one crop covering both aspect ratios and release detail on fit', () => {
  assert.deepEqual(
    unionBounds([
      { left: -4, top: -2, width: 8, height: 4 },
      { left: -1, top: -3, width: 2, height: 6 }
    ]),
    { left: -4, top: -3, width: 8, height: 6 }
  );
  assert.equal(unionBounds([]), null);
});
