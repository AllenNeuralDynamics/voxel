import assert from 'node:assert/strict';
import { test } from 'node:test';

import { type MetadataSchema, type Property, propertyPatch, propertyValues } from '../src/lib/models/metadata.ts';
import { metadataGroups, properties } from '../src/lib/ui/metadata.ts';

function fieldIndex(rows: Property[], path: string) {
  const index = rows.findIndex((row) => row.path.join('.') === path);
  assert.notEqual(index, -1, `Missing field ${path}`);
  return index;
}

test('creating metadata validates input and keeps typed defaults', () => {
  const rows = properties({
    required: ['species'],
    properties: {
      species: { type: 'string', title: 'Species' },
      count: { type: 'integer', default: 0 },
      stained: { type: 'boolean', default: false }
    }
  });
  const species = fieldIndex(rows, 'species');
  const count = fieldIndex(rows, 'count');
  assert.throws(() => propertyValues(rows, {}, false), /Species/);
  assert.throws(() => propertyValues(rows, { [species]: 'Mouse', [count]: '1.5' }, false), /whole number/);
  assert.deepEqual(propertyValues(rows, { [species]: 'Mouse' }, false), { species: 'Mouse', count: 0, stained: false });
});

test('editing metadata sends only changed fields, including explicit clears', () => {
  const rows = properties(
    {
      properties: {
        origin: { properties: { donor: { type: 'string' }, notes: { type: 'string' } } },
        thickness: { type: 'number', default: 12.5 }
      }
    },
    { origin: { donor: 'Mouse 1', notes: 'Left half' } }
  );
  const notes = fieldIndex(rows, 'origin.notes');
  const thickness = fieldIndex(rows, 'thickness');
  assert.deepEqual(propertyValues(rows, {}, true), {});
  assert.deepEqual(propertyValues(rows, { [notes]: '' }, true), { origin: { notes: null } });
  assert.deepEqual(propertyValues(rows, { [thickness]: '0.25' }, true), { thickness: 0.25 });
});

const setupSchema: MetadataSchema = {
  properties: { setup: { anyOf: [{ $ref: '#/$defs/Setup' }, { type: 'null' }] } },
  $defs: {
    Setup: {
      properties: {
        stage: {
          required: ['offset'],
          properties: {
            active: { type: 'boolean', title: 'Stage enabled' },
            offset: { type: 'number', default: 8 }
          }
        }
      }
    }
  }
};

test('task drafts distinguish an empty required field from zero inside an optional group', () => {
  const rows = properties(setupSchema, { setup: { stage: { active: false } } });
  const offset = rows[fieldIndex(rows, 'setup.stage.offset')];
  assert.equal(offset.initial, '');
  assert.equal(offset.required, true);
  assert.deepEqual(propertyPatch(offset, '0'), { setup: { stage: { offset: 0 } } });
  assert.deepEqual(propertyPatch(offset, ''), { setup: { stage: { offset: null } } });
});

test('recorded metadata shows saved values with or without a schema', () => {
  const saved = { setup: { stage: { active: false, count: 0, notes: '' } } };
  function stageValues(schema?: MetadataSchema) {
    const stage = metadataGroups(saved, schema).find((group) => group.heading === 'Setup / Stage');
    assert.ok(stage);
    return Object.fromEntries(stage.rows);
  }

  assert.deepEqual(stageValues(setupSchema), { 'Stage enabled': 'No', Count: '0' });
  assert.deepEqual(stageValues(), { Active: 'No', Count: '0' });
});
