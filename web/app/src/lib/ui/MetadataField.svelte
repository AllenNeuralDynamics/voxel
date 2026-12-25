<script lang="ts">
  import type { Property } from '$lib/models/metadata';
  import { Field, type FieldProblem, NumberBox, Select, TagInput, TextArea, TextBox } from '@voxel/kit';

  let {
    row,
    value,
    live = false,
    disabled = false,
    problem,
    onEditStart,
    onChange
  }: {
    row: Property;
    value: string;
    live?: boolean;
    disabled?: boolean;
    problem?: FieldProblem;
    onEditStart?: () => () => void;
    onChange: (text: string) => unknown;
  } = $props();

  const { field, label } = $derived(row);
</script>

<Field.Row label={label + (row.required ? ' *' : '')} {problem}>
  {#if field.enum || field.type === 'boolean'}
    {@const options = field.enum?.map(String) ?? ['true', 'false']}
    <Select
      aria-label={label}
      {disabled}
      options={row.required && live ? options : ['\u0000', ...options]}
      value={value || null}
      formatLabel={(v) =>
        v === '\u0000' ? 'Clear' : field.type === 'boolean' ? (v === 'true' ? 'Yes' : 'No') : v.replaceAll('_', ' ')}
      onChange={(v) => onChange(v === '\u0000' ? '' : v)}
    />
  {:else if field.type === 'number' || field.type === 'integer'}
    <NumberBox
      aria-label={label}
      {disabled}
      {onEditStart}
      clearable
      step={field.type === 'integer' ? 1 : null}
      value={value === '' ? null : Number(value)}
      onChange={(v) => onChange(v === null ? '' : String(v))}
    />
  {:else if field.type === 'array' && field.items?.type === 'string'}
    <TagInput
      aria-label={label}
      {disabled}
      {onEditStart}
      value={value ? JSON.parse(value) : []}
      onChange={(tags) => onChange(JSON.stringify(tags))}
    />
  {:else if field.type === 'object' || field.type === 'array' || field['x-voxel-editable']}
    <TextArea
      {live}
      {disabled}
      {onEditStart}
      aria-label={label}
      maxRows={6}
      {value}
      placeholder={field.type === 'object' ? 'JSON object' : field.type === 'array' ? 'JSON array' : ''}
      {onChange}
    />
  {:else}
    <TextBox {live} {disabled} {onEditStart} aria-label={label} {value} {onChange} />
  {/if}
</Field.Row>
