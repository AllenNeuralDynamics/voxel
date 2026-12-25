<script lang="ts">
  import { createQueries, createQuery } from '@tanstack/svelte-query';

  import type { Procedure, SampleDetail } from '$lib/api/generated';
  import { queries } from '$lib/api/queries';
  import { runTitle } from '$lib/ui/acquisition';
  import { distinctLabels } from '$lib/ui/labels';
  import { STATUS_TONES } from '$lib/ui/levels';
  import RecordFields from '$lib/ui/RecordFields.svelte';
  import { useHub } from '$lib/ui/shell/context';
  import { moment, shortTime, took } from '$lib/ui/time';
  import { Button } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { Microscope, Plus, Route } from '@voxel/kit/icons';

  import { runPath, RUNS } from '../../runs/navigation';
  import { useSamples } from '../directory.svelte';
  import { batches, historyEntries, manualProcedures } from './history';
  import MetadataFields from './MetadataFields.svelte';

  let { sample }: { sample: SampleDetail } = $props();
  const directory = useSamples();
  const hub = useHub();
  const history = createQuery(() => queries.procedures(sample.id));
  const types = createQuery(() => queries.metadataTypes('procedure'));
  const typeNames = $derived(new Map(types.data?.map((t) => [t.id, t.name])));
  const stations = $derived(new Map(hub.stations.map((s) => [s.id, s.name])));
  const events = $derived(historyEntries(history.data ?? []));
  const ids = $derived(events.flatMap(({ procedures: [p] }) => (p.acquisition ? [p.acquisition.acquisition_id] : [])));
  const sampleFilter = $derived('?sample=' + encodeURIComponent(sample.id));
  const summaries = createQueries(() => ({
    queries: batches(ids).map((id) => ({ ...queries.acquisitions({ id, limit: id.length }), staleTime: 30_000 }))
  }));
  const runs = $derived(new Map(summaries.flatMap((result) => result.data?.items ?? []).map((r) => [r.id, r])));
  const participants = $derived(
    events
      .flatMap(({ procedures: [p] }) => (p.acquisition ? [] : [...p.inputs, ...p.outputs]))
      .filter((id) => id !== sample.id)
  );
  const names = createQueries(() => ({ queries: batches(participants).map((id) => queries.sampleNames(id)) }));
  const labels = $derived(distinctLabels(names.flatMap((result) => Object.entries(result.data ?? {}))));

  function stamp(value: number) {
    return new Date(value / 1000).toISOString();
  }
  function date(at: Date) {
    return at.toLocaleDateString([], {
      month: 'short',
      day: 'numeric',
      year: at.getFullYear() === new Date().getFullYear() ? undefined : 'numeric'
    });
  }
</script>

{#snippet outcome(p: Procedure)}
  <span class={p.status === 'completed' ? 'text-fg-muted' : STATUS_TONES[p.status]}>{displayName(p.status)}</span>
{/snippet}
{#snippet participantsRow(label: string, members: string[])}
  {#if members.length}
    <div>
      <dt>{label}</dt>
      <dd>
        <ul class="grid gap-y-1">
          {#each members as id (id)}
            <li>
              {#if id === sample.id}{sample.name}
              {:else}<a class="text-accent-fg hover:underline" href={directory.href(id)}>{labels.get(id) ?? id}</a>{/if}
            </li>
          {/each}
        </ul>
      </dd>
    </div>
  {/if}
{/snippet}

<header class="mb-2.5 flex min-h-ui-sm flex-wrap items-center gap-x-3 gap-y-1">
  <h2 class="mr-auto font-medium">Procedures</h2>
  {#if ids.length}
    <a class="text-sm text-accent-fg hover:underline" href={RUNS.base + sampleFilter}
      >{ids.length} {ids.length === 1 ? 'run' : 'runs'}</a
    >
  {/if}
  {#if !sample.archived_at && manualProcedures(types.data ?? []).length}
    <Button variant="secondary" onclick={() => (directory.dialog = { kind: 'procedure', sample })}>
      <Plus class="size-4" aria-hidden="true" />Record procedure
    </Button>
  {/if}
</header>

{#if history.isError}
  <div class="flex items-center gap-3 text-sm text-fg-muted" role="status">
    {history.data ? 'Could not refresh procedures' : 'Procedures unavailable'}
    <Button size="sm" variant="secondary" onclick={() => history.refetch()}>Retry</Button>
  </div>
{:else if history.isPending}
  <p class="text-sm text-fg-muted" role="status">Loading procedures…</p>
{:else if !events.length}
  <p class="text-sm text-fg-muted">No recorded procedures</p>
{/if}

<ol class="grid grid-cols-1 gap-4 text-sm">
  {#each events as event (event.id)}
    {@const first = event.procedures[0]}
    {@const acquisition = first.acquisition}
    {@const at = new Date(first.started_at / 1000)}
    <li class="flex flex-wrap items-start gap-x-3 gap-y-1">
      <time
        class="flex flex-[1_1_4rem] flex-wrap gap-x-2 pt-2 tabular-nums"
        datetime={at.toISOString()}
        title={moment(at.toISOString())}
      >
        <span class="font-medium">{date(at)}</span>
        <span class="text-fg-muted">{shortTime(at)}</span>
      </time>
      <article class="min-w-0 flex-[20_1_22rem] overflow-hidden frame-tinted wrap-anywhere">
        <header class="flex flex-wrap items-center gap-x-4 gap-y-1 bg-tint px-3 py-2">
          <h3 class="mr-auto flex items-center gap-2 font-medium">
            {#if acquisition}<Microscope aria-hidden="true" class="size-4 shrink-0 text-fg-muted" />Imaging
            {:else}<Route aria-hidden="true" class="size-4 shrink-0 text-fg-muted" />{typeNames.get(first.type_id) ??
                displayName(first.type_id)}{/if}
          </h3>
          <span class="text-fg-muted">{first.performed_by_name}</span>
          {#if !acquisition}{@render outcome(first)}{/if}
        </header>
        {#if acquisition}
          {@const run = runs.get(acquisition.acquisition_id)}
          {@const title = run ? runTitle(run) : acquisition.acquisition_id}
          <div class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 px-3 py-2">
            <a
              class="font-medium text-accent-fg hover:underline"
              href={runPath(acquisition.acquisition_id, sampleFilter)}>{title}</a
            >
            <span class="text-fg-muted"
              >{stations.get(acquisition.station_id) ?? acquisition.station_id}{#if run}
                {' / ' + (run.instrument_name || run.instrument)}{/if}</span
            >
          </div>
          <table
            class="w-full table-fixed tabular-nums"
            aria-label={'Imaging tasks for ' + sample.name + ' in ' + title}
          >
            <thead class="text-fg-muted"
              ><tr><th scope="col">Task</th><th scope="col">Duration</th><th scope="col">Outcome</th></tr></thead
            >
            <tbody>
              {#each event.procedures as task (task.id)}
                {#if task.acquisition}
                  {@const id = task.acquisition.task_id}
                  <tr class="border-t border-line-faint">
                    <th scope="row"
                      ><a
                        class="text-accent-fg hover:underline"
                        href={runPath(acquisition.acquisition_id, sampleFilter, 'details') +
                          '#task-' +
                          encodeURIComponent(id)}>{id}</a
                      ></th
                    >
                    <td title={moment(stamp(task.started_at))}
                      >{task.ended_at ? took(stamp(task.started_at), stamp(task.ended_at)) : '–'}</td
                    >
                    <td>{@render outcome(task)}</td>
                  </tr>
                {/if}
              {/each}
            </tbody>
          </table>
        {:else}
          <RecordFields>
            {@render participantsRow('Inputs', first.inputs)}
            {@render participantsRow('Outputs', first.outputs)}
            {#if first.ended_at}
              <div>
                <dt>Duration</dt>
                <dd>{took(stamp(first.started_at), stamp(first.ended_at))}</dd>
              </div>
            {/if}
            <MetadataFields record={first} />
          </RecordFields>
        {/if}
      </article>
    </li>
  {/each}
</ol>

<style>
  th,
  td {
    text-align: left;
    font-weight: 400;
    padding: 0.375rem 0.75rem;
  }
  th:nth-child(2),
  th:nth-child(3) {
    width: min(30%, 8rem);
  }
  th:last-child,
  td:last-child {
    text-align: right;
  }
</style>
