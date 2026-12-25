<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import type { MetadataSchemaRef, SampleDetail } from '$lib/api/generated';
  import { queries } from '$lib/api/queries';
  import { propertyValues } from '$lib/models/metadata';
  import { properties } from '$lib/ui/metadata';
  import MetadataField from '$lib/ui/MetadataField.svelte';
  import { Button, Field, Select } from '@voxel/kit';

  import { manualProcedures } from './[sampleId]/history';

  let { kind, existing }: { kind: 'sample' | 'procedure'; existing?: SampleDetail } = $props();
  const types = createQuery(() => ({ ...queries.metadataTypes(kind), enabled: !existing }));
  const offered = $derived(kind === 'procedure' ? manualProcedures(types.data ?? []) : (types.data ?? []));
  const defaultType = $derived(offered.find((type) => type.id === 'voxel-sample') ?? offered[0]);
  let chosen = $state<MetadataSchemaRef>();
  // Keep the version whose fields the operator began filling, even if a new version arrives.
  $effect(() => {
    if (!existing && !chosen && defaultType) chosen = { type_id: defaultType.id, version: defaultType.version };
  });
  const ref = $derived(
    existing ? { type_id: existing.type_id, version: existing.type_version } : (chosen ?? { type_id: '', version: 0 })
  );
  const schema = createQuery(() => ({ ...queries.metadataSchema(ref), enabled: !!ref.type_id }));
  const rows = $derived(properties(schema.data ?? {}, existing?.metadata));
  let edits = $state<Record<number, string>>({});
  const names = $derived(new Map(offered.map((type) => [type.id, type.name])));

  function choose(id: string) {
    const type = offered.find((t) => t.id === id);
    if (type && type.id !== ref.type_id) {
      chosen = { type_id: type.id, version: type.version };
      edits = {};
    }
  }

  export function ready() {
    return !!ref.type_id && !!schema.data;
  }

  export function read() {
    return { type: ref, metadata: propertyValues(rows, edits, !!existing) };
  }
</script>

<Field.Row label="Type">
  {#if existing}
    <span class="flex min-h-ui-sm items-center wrap-anywhere">{existing.type_name}</span>
  {:else if types.isLoadingError}
    <Button type="button" variant="secondary" onclick={() => types.refetch()}>Retry loading types</Button>
  {:else}
    <Select
      aria-label="Type"
      options={[...names.keys()]}
      value={ref.type_id}
      formatLabel={(id) => names.get(id) ?? id}
      placeholder={types.isPending ? 'Loading types…' : 'No types available'}
      disabled={names.size < 2}
      onChange={choose}
    />
  {/if}
</Field.Row>
{#if schema.isLoadingError}
  <div class="col-span-full flex items-center justify-between gap-2 text-sm">
    Could not load properties
    <Button type="button" variant="secondary" onclick={() => schema.refetch()}>Retry</Button>
  </div>
{/if}
{#each rows as row, index (JSON.stringify([ref.type_id, row.path]))}
  {#if row.group && row.group !== rows[index - 1]?.group}
    <div class="col-span-full pt-1 text-sm font-medium wrap-anywhere">{row.group}</div>
  {/if}
  <MetadataField {row} live value={edits[index] ?? row.initial} onChange={(text) => (edits[index] = text)} />
{/each}
