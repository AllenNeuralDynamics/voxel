import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Acquisition, Visit, VisitReport } from '$lib/api/generated';

import { droppedFrameCount, indexVisits, samplesOf, feedAcquisition, volumeOf } from '../src/lib/models/acquisition.ts';
import { describeVolume } from '../src/lib/ui/acquisition.ts';
import { filterVolumes, unfiltered } from '../src/routes/(hub)/runs/[runId]/volumes.ts';

const visit: Visit = {
  task: 'tile',
  profile: 'green',
  folder: 'tile',
  failures: [],
  started_at: '2026-12-01T12:00:00Z',
  ended_at: null,
  result: 'completed',
  channels: {
    green: {
      left: {
        format: 'ome-zarr',
        file: { root: 0, path: 'left.zarr', writer: null },
        closed_at: null,
        frames_collected: 1,
        dropped: [{ first: 0, last: 0 }],
        transform: {
          origin: { x: 0, y: 0, z: 0 },
          shape: [2, 1, 1],
          steps: [
            { x: 0, y: 0, z: 1 },
            { x: 0, y: 1, z: 0 },
            { x: 1, y: 0, z: 0 }
          ]
        }
      }
    }
  }
};
const report: VisitReport = {
  status: 'completed',
  progress: [1, 2],
  images: { left: { coverage: 'gaps', storage: 'available' } }
};

test('filters preserve completed visits with gaps and separate write failures from coverage', () => {
  const gaps = volumeOf(visit, report, 0);
  const image = { ...visit.channels.green.left, frames_collected: 2, dropped: [] };
  const failed = volumeOf(
    { ...visit, result: 'failed', channels: { green: { left: image } } },
    {
      status: 'failed',
      progress: [2, 2],
      images: { left: { coverage: 'completed', storage: 'failed' } }
    },
    1
  );
  const rows = [gaps, failed];
  const { counts, presetCounts } = filterVolumes(['tile'], rows, unfiltered);
  assert.equal(counts.get('completed'), 1);
  assert.equal(counts.get('gaps'), 1);
  assert.equal(counts.has('partial'), false);
  assert.equal(counts.get('write failed'), 1);
  assert.equal(presetCounts.get('Needs review'), 2);
  assert.deepEqual(filterVolumes(['tile'], rows, { tasks: [], statuses: ['completed'] }).order, [0]);
  assert.deepEqual(describeVolume(gaps), { label: 'completed, frame gaps', warning: true });
  assert.deepEqual(describeVolume(failed), { label: 'failed, write failed', warning: false });
});

test('different camera depths still give a complete frame count when both scans finish', () => {
  const left = { ...visit.channels.green.left, frames_collected: 2, dropped: [] };
  const right = {
    ...left,
    frames_collected: 3,
    transform: { ...left.transform, shape: [3, 1, 1] as [number, number, number] }
  };
  const complete = { coverage: 'completed', storage: 'available' } as const;
  const volume = volumeOf(
    { ...visit, channels: { green: { left, right } } },
    { status: 'completed', progress: [2, 3], images: { left: complete, right: complete } },
    0
  );
  assert.deepEqual(volume.frames, { collected: 5, planned: 5 });
  assert.deepEqual(describeVolume(volume), { label: 'completed', warning: false });
});

test('a Station feed waits for matching visit and camera reports and never compacts missing indexes', () => {
  const record: Acquisition = {
    id: 'a',
    revision: 1,
    schema: 'voxel.acquisition/1',
    name: null,
    result: null,
    host: 'station',
    folder: 'raw',
    operator: { id: 'operator', name: 'operator' },
    created_at: '2026-12-01T12:00:00Z',
    started_at: null,
    ended_at: null,
    interruption_detected_at: null,
    failures: [],
    roots: [],
    record_root: null,
    instrument_config: { id: 'scope' },
    instrument_state: { metadata_schema: { type_id: 'imaging', version: 1, body: { type: 'object' } } },
    visits: [visit]
  };
  assert.equal(feedAcquisition(record, undefined), undefined);
  assert.equal(
    feedAcquisition({ ...record, instrument_state: {} }, { status: 'running', visits: [report] }),
    undefined
  );
  assert.equal(feedAcquisition(record, { status: 'running', visits: [{ ...report, images: {} }] }), undefined);
  const sparse: Visit[] = [];
  sparse[1] = visit;
  assert.equal(feedAcquisition({ ...record, visits: sparse }, { status: 'running', visits: [report] }), undefined);
  assert.deepEqual(feedAcquisition(record, { status: 'running', visits: [report] })?.acquisition.visits, [visit]);
});

test('a dropped range includes the first and last frame', () => {
  assert.equal(droppedFrameCount([]), 0);
  assert.equal(
    droppedFrameCount([
      { first: 0, last: 0 },
      { first: 48, last: 50 }
    ]),
    4
  );
});

test('interleaved tasks and profiles keep their original volume numbers', () => {
  const index = indexVisits([
    { task: 'a', profile: 'green' },
    { task: 'b', profile: 'red' },
    { task: 'a', profile: 'red' },
    { task: 'b', profile: 'green' }
  ]);
  assert.deepEqual(
    [...index.byProfile],
    [
      ['green', [0, 3]],
      ['red', [1, 2]]
    ]
  );
  assert.deepEqual([...index.tasks], ['a', 'b']);
  assert.equal(indexVisits([]).tasks.size, 0);
});

test('samples follow started tasks, preserving the first name for each ID', () => {
  const a = { id: 'first', name: 'Cortex' };
  const b = { id: 'second', name: 'Cortex' };
  const started_at = '2026-01-01T00:00:00Z';
  assert.deepEqual(
    samplesOf([
      { started_at: null, sample: { id: 'other', name: 'Other' } },
      { started_at, sample: a },
      { started_at, sample: b },
      { started_at, sample: { ...a, name: 'Renamed' } }
    ]),
    [a, b]
  );
  assert.deepEqual(samplesOf([]), []);
});
