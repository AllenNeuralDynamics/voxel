import type { MetadataSchemaRef } from '$lib/api/generated';

/** 1 field of a metadata type's JSON Schema. `$ref` points into the schema's `$defs` for a group of fields.
 * `x-voxel-editable` marks a field that stays editable after imaging, such as notes. */
export interface MetadataField {
  type?: 'string' | 'number' | 'integer' | 'boolean' | 'array' | 'object' | 'null';
  title?: string;
  default?: unknown;
  enum?: string[];
  items?: { type?: string };
  required?: string[];
  anyOf?: MetadataField[];
  properties?: Record<string, MetadataField>;
  $ref?: string;
  'x-voxel-editable'?: boolean;
}

/** The JSON Schema of the metadata type version that each task's metadata has. */
export interface MetadataSchema extends MetadataField {
  $defs?: Record<string, MetadataField>;
}

/** The metadata type version that each task's metadata fits, with its JSON Schema, as a window chose it. The instrument keeps this copy. */
export interface MetadataSchemaChoice extends MetadataSchemaRef {
  body: MetadataSchema;
}

export type Property = {
  path: string[];
  field: MetadataField;
  label: string;
  group: string;
  required: boolean;
  initial: string;
};

type Values = Record<string, unknown>;

export function isGroup(value: unknown): value is Values {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

export function resolveField(schema: MetadataSchema, field: MetadataField): MetadataField {
  // Pydantic emits an anyOf with a null branch for optional groups.
  const choices = field.anyOf?.filter((item) => item.type !== 'null');
  const base = choices?.length === 1 ? { ...choices[0], ...field } : field;
  if (!base.$ref?.startsWith('#/$defs/')) return base;
  const name = base.$ref.slice('#/$defs/'.length);
  const definition = schema.$defs?.[name];
  // A generated definition title is often a class name, not the label of the field.
  const title = base.title ?? (definition?.title === name ? undefined : definition?.title);
  return { ...definition, ...base, title };
}

function typedValue({ label: name, field }: Property, text: string): unknown {
  switch (field.type) {
    case 'boolean':
      return text === 'true';
    case 'number':
    case 'integer': {
      const number = Number(text);
      if (!Number.isFinite(number) || !text.trim()) throw new Error(`Enter a number for ${name}.`);
      if (field.type === 'integer' && !Number.isInteger(number)) throw new Error(`Enter a whole number for ${name}.`);
      return number;
    }
    case 'array':
    case 'object':
      try {
        return JSON.parse(text);
      } catch {
        throw new Error(`Enter valid JSON for ${name}.`);
      }
    default:
      return text;
  }
}

function write(result: Values, row: Property, value: unknown) {
  let target = result;
  for (const key of row.path.slice(0, -1)) {
    const next = Object.hasOwn(target, key) ? target[key] : undefined;
    const group = isGroup(next) ? next : {};
    Object.defineProperty(target, key, { value: group, enumerable: true, configurable: true });
    target = group;
  }
  Object.defineProperty(target, row.path.at(-1)!, { value, enumerable: true });
}

/** Tasks can clear even a required field until acquisition starts. */
export function propertyPatch(row: Property, text: string): Values {
  const result: Values = {};
  write(result, row, text === '' ? null : typedValue(row, text));
  return result;
}

/** PATCH merges groups recursively. Null removes a property, while omission preserves it. */
export function propertyValues(rows: Property[], edits: Record<number, string>, editing: boolean): Values {
  const result: Values = {};
  rows.forEach((row, index) => {
    const text = edits[index] ?? row.initial;
    if (editing && text === row.initial) return;
    if (!text && row.required) throw new Error(`Enter a value for ${row.label}.`);
    if (!text && !editing && (row.path.length > 1 || row.field.default !== '')) return;
    write(result, row, !text && editing ? null : typedValue(row, text));
  });
  return result;
}
