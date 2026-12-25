import assert from 'node:assert/strict';
import { test } from 'node:test';

import { taskSummaries } from '../src/lib/models/acquisition.ts';
import { execution } from '../src/routes/(hub)/runs/[runId]/history/execution.ts';
import { runPath, runPlaceHref } from '../src/routes/(hub)/runs/navigation.ts';

test('the Hub rail restores a filtered run tab and rejects invalid destinations', () => {
  const query = '?sample=a&sort=-volumes';
  const saved = runPath('run', query, { profile: 'green 1' });
  assert.equal(runPlaceHref(saved), '/runs/run/snapshot/profiles/green%201' + query);
  assert.equal(runPlaceHref('/runs/run/unknown'), '/runs');
  assert.equal(runPlaceHref('/samples/a'), '/runs');
  assert.equal(runPlaceHref(), '/runs');
});

const start = '2026-12-01T23:59:00Z';
const next = '2026-12-02T00:01:00Z';
const end = '2026-12-02T00:02:00Z';
const complete = { started_at: start, ended_at: next, result: 'completed' } as const;
const skipped = { started_at: null, ended_at: null, result: 'skipped' } as const;

test('task summaries keep the recorded outcome and count nonconsecutive visit numbers', () => {
  const task = { sample: null, metadata: {}, started_at: start, ended_at: end };
  const rows = taskSummaries(
    [
      { ...task, id: 'first', visits: [0, 2], status: 'completed' },
      { ...task, id: 'partial', visits: [1, 3], status: 'cancelled' },
      { ...task, id: 'planned', visits: [], status: 'skipped', started_at: null, ended_at: null }
    ],
    [complete, complete, complete, skipped]
  );
  assert.deepEqual(
    rows.map(({ id, status, completed, total }) => [id, status, completed, total]),
    [
      ['first', 'completed', 2, 2],
      ['partial', 'cancelled', 1, 2],
      ['planned', 'skipped', 0, 0]
    ]
  );
});

test('interleaved visits share a task span, and failures retain the original volume number', () => {
  const record = {
    started_at: start,
    ended_at: end,
    interruption_detected_at: null,
    result: 'failed',
    visits: [
      { task: 'b', started_at: next, ended_at: end, result: 'failed' },
      { task: 'a', ...complete },
      { task: 'b', ...complete, started_at: '2026-12-02T00:00:00Z' },
      { task: 'c', ...skipped }
    ]
  } as const;
  const rows = taskSummaries(
    [
      {
        id: 'b',
        visits: [0, 2],
        status: 'failed',
        sample: null,
        metadata: {},
        started_at: '2026-12-02T00:00:00Z',
        ended_at: end
      },
      { id: 'a', visits: [1], status: 'completed', sample: null, metadata: {}, started_at: start, ended_at: next },
      { id: 'c', visits: [3], status: 'skipped', sample: null, metadata: {}, started_at: null, ended_at: null }
    ],
    record.visits
  );
  assert.deepEqual(execution(record, rows), [
    { kind: 'started', at: start },
    { kind: 'task', row: rows[1], at: start },
    { kind: 'task', row: rows[0], at: '2026-12-02T00:00:00Z' },
    { kind: 'failure', at: end, volume: 0 },
    { kind: 'ended', at: end }
  ]);
});

test('an interrupted run records detection separately from an unknown end time', () => {
  const record = { started_at: start, ended_at: null, interruption_detected_at: end, visits: [complete] };
  assert.deepEqual(execution(record, []).at(-1), { kind: 'detected', at: end });
});
