<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import { ApiError } from '$lib/api/client';
  import type { SampleDetail } from '$lib/api/generated';
  import { queries } from '$lib/api/queries';
  import RecordFields from '$lib/ui/RecordFields.svelte';
  import { useHub } from '$lib/ui/shell/context';
  import { moment } from '$lib/ui/time';
  import { Button, CopyButton, DropdownMenu } from '@voxel/kit';
  import { Link, Plus } from '@voxel/kit/icons';

  import { useSamples } from '../directory.svelte';
  import Lineage from './Lineage.svelte';
  import MetadataFields from './MetadataFields.svelte';
  import ProcedureHistory from './ProcedureHistory.svelte';

  const directory = useSamples();
  const { record } = directory;
  const hub = useHub();
  const people = createQuery(() => queries.people());
  const sample = $derived(record.data);
  const actor = $derived(sample?.created_by);
  const registeredBy = $derived(
    people.data?.find((p) => p.id === actor)?.name ??
      hub.stations.find((s) => s.id === actor)?.name ??
      actor?.replace(/^computer:/, '')
  );
</script>

{#snippet properties(sample: SampleDetail)}
  <section>
    <h2>Properties</h2>
    <RecordFields>
      <div>
        <dt>Type</dt>
        <dd>{sample.type_name}</dd>
      </div>
      <MetadataFields record={sample} />
    </RecordFields>
  </section>
{/snippet}

<div
  bind:this={directory.notebook}
  role="region"
  aria-label={sample ? 'Sample notebook, ' + sample.name : 'Sample notebook'}
  tabindex="-1"
  class="min-h-0 flex-1 overflow-auto outline-none"
>
  {#if sample}
    {@const linked = sample.parents.length || sample.children.length}
    <div class="notebook p-inset">
      <div class="context">
        <div class="lineage">
          <section>
            <header class="mb-2.5 flex min-h-ui-sm items-center justify-between gap-2">
              <h2>Lineage</h2>
              {#if !sample.archived_at}
                {@const current = sample}
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger>
                    {#snippet child({ props })}
                      <Button
                        {...props}
                        size="icon-sm"
                        variant="secondary"
                        aria-label="Add to lineage"
                        title="Add to lineage"
                      >
                        <Plus aria-hidden="true" class="size-4" />
                      </Button>
                    {/snippet}
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Content align="end" sideOffset={6}>
                    <DropdownMenu.Item onclick={() => (directory.dialog = { kind: 'derive', sample: current })}>
                      <Plus aria-hidden="true" />Create derived sample
                    </DropdownMenu.Item>
                    <DropdownMenu.Item onclick={() => (directory.dialog = { kind: 'link', sample: current })}>
                      <Link aria-hidden="true" />Link existing parent
                    </DropdownMenu.Item>
                  </DropdownMenu.Content>
                </DropdownMenu.Root>
              {/if}
            </header>
            <Lineage {sample} />
          </section>
          {#if !linked}{@render properties(sample)}{/if}
        </div>
        <div class="facts">
          {#if linked}{@render properties(sample)}{/if}
          <section>
            <h2>Record</h2>
            <RecordFields>
              <div>
                <dt>Registered</dt>
                <dd>{moment(new Date(sample.created_at / 1000).toISOString())}</dd>
              </div>
              <div>
                <dt>Added by</dt>
                <dd>{registeredBy}</dd>
              </div>
              <div>
                <dt>Sample ID</dt>
                <dd class="flex items-center gap-2">
                  <code class="min-w-0 flex-1 text-xs">{sample.id}</code>
                  <CopyButton text={sample.id} label="Copy sample ID" />
                </dd>
              </div>
            </RecordFields>
          </section>
        </div>
      </div>
      <section class="history"><ProcedureHistory {sample} /></section>
    </div>
  {:else}
    <div class="flex h-full items-center justify-center gap-3 text-sm text-fg-muted">
      <p role="status">
        {record.isPending
          ? 'Loading sample…'
          : record.error instanceof ApiError && record.error.status === 404
            ? 'Sample not found'
            : 'Sample unavailable'}
      </p>
      {#if record.isError}
        <Button
          size="sm"
          variant="secondary"
          onclick={() => {
            directory.focusNotebook();
            void record.refetch();
          }}>Retry</Button
        >
      {/if}
    </div>
  {/if}
</div>

<style>
  /* Context wraps above the timeline, then lineage and properties wrap independently. */
  .notebook,
  .context {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 1.5rem 2rem;
  }
  .notebook {
    flex-direction: row-reverse;
    max-width: 80rem;
    margin-inline: auto;
  }
  .context {
    flex: 1 1 23rem;
    min-width: 0;
  }
  .history {
    flex: 4 1 36rem;
    min-width: 0;
  }
  .lineage {
    flex: 1 1 16rem;
    min-width: 0;
  }
  .facts {
    flex: 1 1 19rem;
  }
  .lineage,
  .facts {
    display: grid;
    min-width: 0;
    gap: 1.5rem;
    grid-template-columns: minmax(0, 1fr);
  }
  h2 {
    font-weight: 500;
  }
  section > h2 {
    margin-bottom: 0.625rem;
  }
</style>
