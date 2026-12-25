<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import { acquisitionLogPage, queries } from '$lib/api/queries';
  import LogPanel from '$lib/ui/diagnostics/LogPanel.svelte';
  import { moment, time, took } from '$lib/ui/time';
  import { Button } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { Maximize2, Minimize2 } from '@voxel/kit/icons';

  import { useRun } from '../run.svelte';
  import { execution } from './execution';
  import RecordedIssues from './RecordedIssues.svelte';

  const shown = useRun();
  const { record: run, issues, report, taskSummaries } = $derived(shown.acquisition);
  const events = $derived(execution(run, taskSummaries));
  const reference = $derived(new Date(run.started_at ?? run.created_at));
  const multipleDays = $derived(events.some(({ at }) => new Date(at).toDateString() !== reference.toDateString()));
  const finished = $derived(run.result !== null);
  let expanded = $state(false);
  const logAction = $derived(expanded ? 'Restore execution history' : 'Expand run log');
  const dateLabel = (at: Date) => at.toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });
  const { id } = shown;
  const log = createQuery(() => queries.acquisitionLog(id, shown.source, finished));
  const more = $derived(log.data?.next_after_seq != null);

  // A run may end while History is open or while a request is in flight.
  $effect(() => {
    if (finished && log.data && !log.data.ended && !more && !log.isFetching && !log.isError) {
      void log.refetch();
    }
  });

  // Export always walks the complete log, independently of how far the user has paged.
  function loadPage(after_seq: number, signal?: AbortSignal) {
    return acquisitionLogPage(id, after_seq, signal);
  }
</script>

<div class="history h-full overflow-y-auto p-inset @min-[50rem]/run:px-6 @min-[50rem]/run:py-5" class:expanded>
  <div class="columns mx-auto grid max-w-[76rem] grid-cols-1 gap-6">
    <div class="execution min-w-0 space-y-6" hidden={expanded}>
      <section>
        <header>
          <h2>Execution</h2>
          <span class="text-sm text-fg-muted">{dateLabel(reference)}</span>
        </header>
        <ol class="divide-y divide-line-faint frame-tinted text-sm tabular-nums">
          {#each events as event, i (i)}
            {@const at = new Date(event.at)}
            <li class="grid grid-cols-[5rem_minmax(0,1fr)] items-baseline gap-x-2 px-3 py-2.5">
              <time class="text-fg-muted" datetime={event.at} title={moment(event.at)}>
                {#if multipleDays}<span class="block"
                    >{at.toLocaleDateString([], { month: 'short', day: 'numeric' })}</span
                  >{/if}
                {time(at)}
              </time>
              {#if event.kind === 'task'}
                {@const row = event.row}
                {@const sample = row.sample}
                <div class="min-w-0 wrap-anywhere">
                  <div class="flex flex-wrap items-baseline justify-between gap-x-2">
                    <h3 class="font-medium">{row.id}</h3>
                    {#if row.ended_at}
                      <span class="text-fg-muted" title={'First start to last end, ' + moment(row.ended_at)}
                        >{took(row.started_at, row.ended_at)}</span
                      >
                    {:else if row.status === 'running'}
                      <span class="text-accent-fg">Running</span>
                    {/if}
                  </div>
                  {#if sample}<p class="mt-1 text-fg-muted">{sample.name || sample.id}</p>{/if}
                  <p class="text-fg-muted">
                    {row.completed} of {row.total}
                    {row.total === 1 ? 'volume' : 'volumes'} completed
                  </p>
                </div>
              {:else if event.kind === 'failure'}
                <div class="flex flex-wrap justify-between gap-x-2">
                  <a class="text-accent-fg hover:underline" href={shown.href('data', '#volume-' + event.volume)}
                    >Volume {event.volume}</a
                  >
                  <span class="text-fg-muted">Failed</span>
                </div>
              {:else if event.kind === 'started'}
                <span class="font-medium">Run started</span>
              {:else if event.kind === 'detected'}
                <span class="font-medium">Interruption detected</span>
              {:else}
                <div class="flex flex-wrap justify-between gap-x-2">
                  <span class="font-medium">Run ended</span><span class="text-fg-muted"
                    >{displayName(report.status)}</span
                  >
                </div>
              {/if}
            </li>
          {:else}
            <li class="px-3 py-2.5 text-fg-muted">{displayName(report.status)}</li>
          {/each}
        </ol>
      </section>
      {#if issues.length}<RecordedIssues />{/if}
    </div>
    <section class="log flex min-w-0 flex-col">
      <header>
        <h2>Run log</h2>
        {#if expanded || log.data?.items.length || !finished}
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={logAction}
            title={logAction}
            onclick={() => (expanded = !expanded)}
          >
            {#if expanded}<Minimize2 class="size-4" aria-hidden="true" />{:else}<Maximize2
                class="size-4"
                aria-hidden="true"
              />{/if}
          </Button>
        {/if}
      </header>
      <p role="status" class="text-sm text-fg-muted">
        {log.isError
          ? 'Could not load the run log.'
          : log.isPending
            ? 'Loading log…'
            : finished && !log.data?.items.length && !more
              ? 'No recorded log lines'
              : ''}
      </p>
      {#if !log.isPending && (!finished || more || log.isError || log.data?.items.length)}
        <LogPanel
          class="@container/log min-h-0 min-w-0 flex-1 overflow-hidden frame-tinted"
          lines={log.data?.items ?? []}
          {loadPage}
          fileName={id}
          emptyText={log.isFetching ? 'Loading log…' : log.isError ? '' : 'No recorded log lines'}
        >
          {#snippet actions()}
            {#if log.isError || more || !finished}
              <Button variant="secondary" size="sm" disabled={log.isFetching} onclick={() => log.refetch()}>
                {log.isError ? 'Retry' : more ? 'Show more' : 'Refresh'}
              </Button>
            {/if}
          {/snippet}
        </LogPanel>
      {/if}
    </section>
  </div>
</div>

<style>
  header {
    display: flex;
    min-height: var(--ui-sm);
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    margin-bottom: 0.5rem;
    font-weight: 500;
  }
  .expanded .columns {
    height: 100%;
    max-width: none;
    grid-template-rows: minmax(0, 1fr);
  }
  .log {
    min-height: 0;
  }
  @container run (width >= 56rem) {
    .history:not(.expanded) .columns {
      height: 100%;
      grid-template-columns: minmax(0, 38fr) minmax(0, 62fr);
      grid-template-rows: minmax(0, 1fr);
    }
    .execution {
      overflow-y: auto;
    }
  }
  @container run (width < 56rem) {
    .history:not(.expanded) .log {
      max-height: clamp(24rem, 65vh, 50rem);
    }
  }
</style>
