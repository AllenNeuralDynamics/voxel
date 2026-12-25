import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Image, Transform, Visit, VisitReport } from '$lib/api/generated';

import { volumeOf } from '../src/lib/models/acquisition.ts';
import { footprint, footprintGroups, imageCorners, geometryGroups, geometryOf } from '../src/lib/models/geometry.ts';
import { acquisitionOrientations } from '../src/lib/ui/spatial/acquisition-orientations.ts';
import { coverageTone, liveImages, volumeBoxes } from '../src/lib/ui/spatial/volumes.ts';

const scan: Transform = {
  origin: { x: 10, y: 20, z: 30 },
  shape: [3, 5, 4],
  steps: [
    { x: 1, y: 0, z: -2 },
    { x: 0, y: 1, z: 0 },
    { x: 2, y: 0, z: 0 }
  ]
};

test('orientations follow distinct planned image planes, including mirrored cameras and single frames', () => {
  const flat = footprint(scan);
  const [sweep, rows, columns] = flat.edges;
  const orientations = acquisitionOrientations([
    flat,
    { center: flat.center, edges: [sweep, rows, [-8, 0, 0]] },
    { center: flat.center, edges: [[0, 0, 0], [0, 0, 5], columns] }
  ]);
  assert.deepEqual(
    orientations.map((v) => (typeof v === 'string' ? v : v.label)),
    ['Overview', 'Image plane 1', 'Scan profile 1', 'Image plane 2', 'XY', 'XZ', 'YZ']
  );
  assert.deepEqual(acquisitionOrientations([]).slice(1), ['XY', 'XZ', 'YZ']);
});

test('an oblique scan keeps the same image and profile directions when the sweep reverses', () => {
  const box = footprint(scan);
  box.edges = [
    [4, 0, 0],
    [1, 0, 1],
    [0, 3, 0]
  ];
  const orientations = acquisitionOrientations([box]);
  box.edges[0] = [-4, 0, 0];
  const reversed = acquisitionOrientations([box]);
  const [, image, profile] = orientations;
  assert.ok(typeof image === 'object' && typeof profile === 'object');
  assert.equal(image.label, 'Image plane');
  assert.equal(typeof orientations[0] === 'object' && orientations[0].origin, undefined);
  assert.deepEqual(image.origin, [0, 0, 0]);
  assert.deepEqual(profile.origin, [0, 0, 0]);
  assert.equal(profile.label, 'Scan profile');
  assert.ok(Math.abs(image.eye[0] - Math.SQRT1_2) < 1e-10);
  assert.ok(Math.abs(image.eye[2] + Math.SQRT1_2) < 1e-10);
  assert.ok(Math.abs(profile.eye[1] + 1) < 1e-10);
  for (const [i, view] of [image, profile].entries()) {
    const other = reversed[i + 1];
    assert.ok(typeof other === 'object');
    for (const key of ['up', 'eye'] as const) {
      assert.ok(other[key].every((n, j) => Math.abs(n - view[key][j]) < 1e-10));
    }
  }
});

test('an oblique reverse sweep preserves physical sampling and spans the first and last frame centers', () => {
  const geometry = geometryOf(scan);
  assert.equal(geometry.aligned, false);
  assert.deepEqual(geometry.sampling, [2, 1, Math.sqrt(5)]);
  assert.deepEqual(footprint(scan), {
    center: [14, 22, 28],
    edges: [
      [2, 0, -4],
      [0, 5, 0],
      [8, 0, 0]
    ]
  });
});

test('only identical recorded transforms share geometry, including direction and unrounded position', () => {
  const images = ['a', 'b', 'c', 'd', 'e'].map((camera) => ({
    camera,
    channel: 'green',
    image: { transform: structuredClone(scan), frames_collected: 3 }
  }));
  images[1].image.transform.steps[0].z = -1;
  images[2].image.transform.origin.x += 0.0001;
  images[3].image.transform.shape[0] = 99;
  images[4].channel = 'red';
  images[4].image.transform.origin = { z: 30, x: 10, y: 20 };
  images[4].image.frames_collected = 2;
  assert.deepEqual(
    geometryGroups(images).map((group) => group.cameras),
    [['a', 'e'], ['b'], ['c'], ['d']]
  );
});

test('cropping the far edge of a camera leaves the near edge exactly at the stage origin', () => {
  const frame: Transform = {
    origin: { x: 0.5, y: 0.115, z: 0 },
    shape: [1, 1024, 2048],
    steps: [
      { x: 0, y: 0, z: 0 },
      { x: 0, y: 0.23, z: 0 },
      { x: 1, y: 0, z: 0 }
    ]
  };
  const full = imageCorners(frame);
  const cropped = imageCorners({ ...frame, shape: [1, 1023, 2048] });
  assert.deepEqual(cropped[0], { x: 0, y: 0, z: 0 });
  assert.deepEqual(cropped.slice(0, 2), full.slice(0, 2));
});

const collected: Image = {
  format: 'ome-zarr',
  transform: scan,
  file: null,
  frames_collected: 3,
  dropped: [],
  closed_at: null
};

function recorded(
  index: number,
  cameras: Record<string, Image>,
  status: VisitReport['status'],
  states: VisitReport['images']
) {
  const visit: Visit = {
    task: 'tile',
    profile: 'green',
    folder: '',
    started_at: null,
    ended_at: null,
    result: status === 'running' || status === 'pending' ? null : status,
    failures: [],
    channels: { green: cameras }
  };
  return volumeOf(visit, { status, progress: [0, 3], images: states }, index);
}

test('Station Run, Reference and Hub Runs agree on the collected extents and gaps of a reverse sweep', () => {
  const interrupted: Image = {
    ...collected,
    transform: { ...scan, shape: [10, 5, 4] },
    frames_collected: 5,
    dropped: [{ first: 2, last: 3 }]
  };
  const volumes = [
    recorded(0, { left: interrupted }, 'interrupted', { left: { coverage: 'partial', storage: 'available' } }),
    recorded(1, { left: { ...collected, frames_collected: 0 } }, 'skipped', {
      left: { coverage: 'skipped', storage: 'failed' }
    })
  ];
  const map = volumeBoxes(volumes);
  assert.equal(map.acquiredCount, 1);
  assert.deepEqual(
    map.collected.map((box) => box.order),
    [0, 0]
  );
  assert.deepEqual(
    map.boxes.map((box) => box.status),
    ['interrupted', 'skipped']
  );
  const expected = [footprint({ ...scan, shape: [2, 5, 4] }), footprint({ ...scan, origin: { x: 14, y: 20, z: 22 } })];
  for (const parts of [map.collected, liveImages([], volumes).collected]) {
    assert.deepEqual(
      parts.map(({ center, edges }) => ({ center, edges })),
      expected
    );
    assert.deepEqual(
      parts.map((part) => part.index),
      [0, 0]
    );
  }
});

test('coincident images retain distinct coverage, and a full camera cannot complete another camera', () => {
  const reversed: Image = {
    ...collected,
    transform: {
      ...scan,
      origin: { x: 12, y: 20, z: 26 },
      steps: [{ x: -1, y: 0, z: 2 }, scan.steps[1], scan.steps[2]]
    }
  };
  assert.equal(Array.from(footprintGroups([collected, reversed])).length, 1);
  assert.equal(
    geometryGroups([
      { camera: 'a', image: collected },
      { camera: 'b', image: reversed }
    ]).length,
    2
  );
  const full = { coverage: 'completed', storage: 'available' } as const;
  const a = recorded(0, { left: collected, right: reversed }, 'completed', { left: full, right: full });
  const b = recorded(1, { left: collected, right: { ...reversed, frames_collected: 2 } }, 'cancelled', {
    left: full,
    right: { coverage: 'partial', storage: 'available' }
  });
  const map = volumeBoxes([a, b]);
  assert.equal(map.boxes.length, 2);
  assert.deepEqual(
    map.collected.map((box) => [box.index, box.images.length, coverageTone(box)]),
    [
      [0, 2, 'Collected'],
      [1, 1, 'Collected'],
      [1, 1, 'Partial']
    ]
  );
  assert.deepEqual(map.collected[2].edges, footprint({ ...reversed.transform, shape: [2, 5, 4] }).edges);
});

test('a live image grows only as the recorder accepts frames and keeps its original visit index', () => {
  const extents = [0, 1, 2, 3].map((frames) => {
    const volume = recorded(7, { left: { ...collected, frames_collected: frames } }, 'running', {
      left: { coverage: frames === 3 ? 'completed' : frames ? 'collecting' : 'pending', storage: 'writing' }
    });
    const { expected, collected: pieces } = liveImages([], [volume]);
    assert.equal(expected[0].index, 7);
    assert.deepEqual(expected[0].edges, footprint(scan).edges);
    return pieces[0]?.edges[0][0];
  });
  assert.deepEqual(extents, [undefined, 0, 1, 2]);
});
