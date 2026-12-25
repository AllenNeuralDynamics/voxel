<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import type { Procedure, SampleDetail } from '$lib/api/generated';
  import { queries } from '$lib/api/queries';
  import { metadataGroups } from '$lib/ui/metadata';

  let { record }: { record: SampleDetail | Procedure } = $props();
  const schema = createQuery(() => ({
    ...queries.metadataSchema({ type_id: record.type_id, version: record.type_version }),
    enabled: Object.keys(record.metadata).length > 0
  }));
  const groups = $derived(metadataGroups(record.metadata, schema.data));
</script>

{#each groups as group, index (index)}
  {#each group.rows as [label, value], i (i)}
    <div>
      <dt>{group.heading ? group.heading + ' / ' + label : label}</dt>
      <dd class="whitespace-pre-wrap">{value}</dd>
    </div>
  {/each}
{/each}
