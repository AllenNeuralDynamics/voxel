import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { Procedure } from '../src/lib/api/generated/types.gen.ts';
import { distinctLabels, summarizeLabels } from '../src/lib/ui/labels.ts';
import { historyEntries, manualProcedures } from '../src/routes/(hub)/samples/[sampleId]/history.ts';
import { parseQuery, queryString, request, samplePath, withFilters } from '../src/routes/(hub)/samples/navigation.ts';

test('manual entry keeps acquisition imaging out of the procedure options', () => {
  const imaging = { id: 'voxel-imaging', applies_to: 'procedure' as const, name: 'Imaging', version: 1 };
  const sectioning = { ...imaging, id: 'sectioning', name: 'Sectioning' };
  assert.deepEqual(manualProcedures([imaging, sectioning]), [sectioning]);
});

test('a related sample link preserves the directory filters and sort order', () => {
  const query = parseQuery('?q=brain&type=section&parent=a&parent=b&runs=yes&sort=name');
  const link = new URL(samplePath('child', queryString(query)), 'http://localhost');
  assert.equal(link.pathname, '/samples/child');
  assert.deepEqual(request(parseQuery(link.search), 500, 'next'), {
    q: 'brain',
    type_id: ['section'],
    parent: ['a', 'b'],
    has_runs: true,
    sort: 'name',
    desc: false,
    cursor: 'next',
    limit: 500
  });
});

test('unknown sort values fall back to newest first and run count sorting is independent of run filters', () => {
  assert.equal(queryString(parseQuery('?sort=constructor')), '');
  const query = parseQuery('?sort=-runs&runs=no');
  assert.equal(request(query, 100)?.has_runs, false);
  assert.equal(queryString(withFilters(query, { runs: ['yes', 'no'] })), '?sort=-runs');
});

test('only repeated names get an identifier in the directory and filter summaries', () => {
  const names = distinctLabels([
    ['12345678-ab', 'Brain'],
    ['abcdef12-cd', 'Brain'],
    ['other', 'Section']
  ]);
  assert.deepEqual([...names.values()], ['Brain (12345678)', 'Brain (abcdef12)', 'Section']);
  const chosen = ['12345678-ab', 'other'];
  assert.equal(summarizeLabels(names, chosen, false), 'Brain (12345678), Section');
  assert.equal(summarizeLabels(names, chosen, true), 'Brain (12345678) +1');
  assert.equal(summarizeLabels(names, ['unlisted'], false), 'unlisted');
});

test('history keeps each run together and tasks in acquisition order, including failures', () => {
  const procedure = (id: string, run?: string): Procedure => ({
    id,
    type_id: run ? 'imaging' : 'staining',
    type_version: 1,
    metadata: {},
    revision: 1,
    created_at: 0,
    created_by: 'user',
    updated_at: 0,
    updated_by: 'user',
    archived_at: null,
    started_at: 0,
    ended_at: 1,
    inputs: ['brain'],
    outputs: [],
    performed_by: 'user',
    performed_by_name: 'Operator',
    status: id === 'second' ? 'failed' : 'completed',
    acquisition: run ? { acquisition_id: run, station_id: 'station', task_id: id } : null
  });
  const first = procedure('first', 'a');
  const second = procedure('second', 'a');
  const manual = procedure('a');
  const last = procedure('last', 'b');
  assert.deepEqual(
    historyEntries([first, second, manual, last]).map((entry) => entry.procedures),
    [[last], [manual], [first, second]]
  );
});
