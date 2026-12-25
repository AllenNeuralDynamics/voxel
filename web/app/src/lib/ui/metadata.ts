import { displayName } from '@voxel/kit/format';

import { isGroup, resolveField, type MetadataField, type MetadataSchema, type Property } from '../models/metadata.ts';

/** New records start at the schema defaults. Existing records keep absent fields absent. */
export function properties(schema: MetadataSchema, saved?: Record<string, unknown>): Property[] {
  const ancestors = new Set<MetadataField['properties']>();
  function visit(
    group: MetadataField,
    values: Record<string, unknown>,
    prefix: string[],
    required: boolean,
    heading: string
  ): Property[] {
    const rows: Property[] = [];
    const nested: Property[] = [];
    const notes: Property[] = [];
    ancestors.add(group.properties);
    for (const [key, definition] of Object.entries(group.properties ?? {})) {
      const field = resolveField(schema, definition);
      const label = field.title ?? displayName(key);
      const path = [...prefix, key];
      const needed = required && !!group.required?.includes(key);
      const value = Object.hasOwn(values, key) ? values[key] : saved || !required ? undefined : field.default;
      // A recursive schema can still be entered as JSON at the first repeated group.
      if (field.properties && !ancestors.has(field.properties)) {
        const title = heading ? heading + ' / ' + label : label;
        nested.push(...visit(field, isGroup(value) ? value : {}, path, needed || isGroup(value), title));
        continue;
      }
      const initial = value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value);
      const target = field['x-voxel-editable'] ? notes : rows;
      target.push({ path, field, label, group: heading, required: needed, initial });
    }
    ancestors.delete(group.properties);
    return [...rows, ...nested, ...notes];
  }
  return visit(schema, saved ?? {}, [], true, '');
}

type Row = [label: string, value: string];
type Group = { heading: string; rows: Row[] };

function scalar(value: unknown): string {
  if (value == null || value === '') return '–';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return String(value);
}

/** Use the frozen schema for labels and ordering. Only show values present in the recording. */
export function metadataGroups(data: Record<string, unknown>, schema: MetadataSchema = {}): Group[] {
  function group(heading: string, data: object, fields: MetadataField['properties']): Group[] {
    const rows: Row[] = [];
    const nested: Group[] = [];
    const notes: Row[] = [];
    const values = new Map<string, unknown>(Object.entries(data));
    const keys = new Set([...Object.keys(fields ?? {}), ...values.keys()]);
    for (const key of keys) {
      if (!values.has(key)) continue;
      const value = values.get(key);
      if (value == null || value === '' || (typeof value === 'object' && !Object.keys(value).length)) continue;
      const field = resolveField(schema, fields?.[key] ?? {});
      const label = field.title ?? displayName(key);
      const path = heading ? heading + ' / ' + label : label;
      const target = field['x-voxel-editable'] ? notes : rows;
      if (Array.isArray(value) && !value.some((v) => v && typeof v === 'object')) {
        target.push([label, value.map(scalar).join('\n') || '–']);
      } else if (typeof value === 'object') {
        nested.push(...group(path, value, field.properties));
      } else if (typeof value === 'string' && field.enum?.includes(value)) {
        target.push([label, value.replaceAll('_', ' ')]);
      } else {
        target.push([label, scalar(value)]);
      }
    }
    if (!nested.length) return [{ heading, rows: [...rows, ...notes] }];
    if (rows.length) nested.unshift({ heading, rows });
    if (notes.length) nested.push({ heading, rows: notes });
    return nested;
  }

  return group('', data, schema.properties).filter((item) => item.rows.length);
}
