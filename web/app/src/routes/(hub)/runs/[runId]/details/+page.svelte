<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import { page } from '$app/state';
  import { queries } from '$lib/api/queries';
  import { isLive } from '$lib/models/acquisition';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { metadataGroups } from '$lib/ui/metadata';
  import RecordFields from '$lib/ui/RecordFields.svelte';
  import { STATION_WINDOW, windowLink } from '$lib/ui/shell/windows.svelte';
  import { moment, took } from '$lib/ui/time';
  import { CopyButton } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';

  import { samplePath } from '../../../samples/navigation';
  import { useRun } from '../run.svelte';

  const shown = useRun();
  const { rawData: raw, stationName, instrumentName } = $derived(shown);
  const { record: run, taskSummaries, samples, metadata, progress, images } = $derived(shown.acquisition);
  const live = $derived(isLive(progress));
  const currentNames = createQuery(() =>
    queries.sampleNames(taskSummaries.flatMap(({ sample }) => (sample ? [sample.id] : [])))
  );

  const rows = $derived(
    taskSummaries.map((row) => ({
      ...row,
      groups: metadataGroups(row.metadata, metadata?.body)
    }))
  );
  // An imaging task link can arrive before the run has loaded.
  const target = $derived(rows.find((row) => '#task-' + encodeURIComponent(row.id) === page.url.hash)?.id);
  $effect(() => {
    if (target) document.getElementById('task-' + target)?.scrollIntoView({ block: 'center' });
  });

  const grouped = $derived(rows.some((row) => row.groups.length));
  // Folder names can be reused. Only link to an installed rig with the recorded ID.
  const inventory = createQuery(() => ({
    ...queries.instruments(shown.stationId),
    enabled: !!shown.station?.online
  }));
  const workspace = $derived.by(() => {
    const id = run.instrument_config.id;
    if (!id || !shown.station?.online || !inventory.isSuccess) return;
    const name = Object.keys(inventory.data).find((key) => inventory.data[key].id === id);
    if (name) return `/stations/${shown.stationId}/instruments/${encodeURIComponent(name)}/run`;
  });
</script>

{#snippet status(value: string)}
  <span class={value === 'completed' ? 'text-fg-muted' : STATUS_TONES[value]}>{displayName(value)}</span>
{/snippet}

<div class="h-full overflow-auto p-inset @min-[50rem]/run:px-6 @min-[50rem]/run:py-5">
  <div class="details mx-auto max-w-[76rem]">
    <section class="acquisition">
      <header>
        <h2>Acquisition</h2>
        <span class="text-sm">{@render status(progress.status)}</span>
      </header>
      <RecordFields>
        <div>
          <dt>Instrument</dt>
          <dd>
            {#if workspace}
              <a
                class="text-accent-fg hover:underline"
                title="Open instrument in the Station window"
                aria-label={stationName + ' / ' + instrumentName + ', opens in the Station tab'}
                {...windowLink(STATION_WINDOW, workspace)}
                >{stationName}<span class="px-1.5">/</span><span class="font-medium">{instrumentName}</span></a
              >
            {:else}
              <a
                class="text-accent-fg hover:underline"
                title="Open station in the Station window"
                {...windowLink(STATION_WINDOW, '/stations/' + shown.stationId)}>{stationName}</a
              ><span class="separator">/</span><span class="font-medium">{instrumentName}</span>
            {/if}
          </dd>
        </div>
        <div>
          <dt>Operator</dt>
          <dd>{run.operator.name || '–'}</dd>
        </div>
        <div>
          <dt>Started</dt>
          <dd>{moment(run.started_at)}</dd>
        </div>
        {#if run.ended_at}
          <div>
            <dt>Ended</dt>
            <dd>{moment(run.ended_at)}</dd>
          </div>
        {/if}
        <div>
          <dt>{live ? 'Elapsed' : 'Duration'}</dt>
          <dd>{took(run.started_at, run.ended_at ?? (live ? shown.now.toISOString() : null))}</dd>
        </div>
        <div>
          <dt>Volumes</dt>
          <dd>{progress.completed} of {progress.visits} completed</dd>
        </div>
        <div>
          <dt>Images</dt>
          <dd>{images.completed} of {images.total} with all frames</dd>
        </div>
        {#if samples.length}
          <div>
            <dt>Samples</dt>
            <dd>{samples.length} in started tasks</dd>
          </div>
        {/if}
      </RecordFields>
    </section>

    <section class="tasks">
      <header>
        <h2>Tasks</h2>
        {#if metadata}
          <span class="min-w-0 text-right text-sm wrap-anywhere text-fg-muted"
            >{metadata.body?.title || metadata.type_id} v{metadata.version}</span
          >
        {/if}
      </header>
      {#if rows.length}
        <div class="columns legend text-fg-muted" aria-hidden="true">
          <span>Task</span><span class="sample">Sample</span><span>Status</span><span class="text-right">Volumes</span>
        </div>
        <ul
          class={[
            'grid grid-cols-1 text-sm tabular-nums',
            grouped ? 'gap-4' : 'divide-y divide-line-faint frame-tinted'
          ]}
        >
          {#each rows as row (row.id)}
            {@const sample = row.sample}
            {@const current = sample && currentNames.data?.[sample.id]}
            <li
              id={'task-' + row.id}
              class:bg-element-selected={target === row.id}
              class={grouped ? 'overflow-hidden frame-tinted' : ''}
            >
              <div class="columns" class:bg-tint={grouped}>
                <h3 class="font-medium wrap-anywhere">{row.id}</h3>
                <span class="sample relative wrap-anywhere">
                  <span class="sr-only">Sample </span>{#if sample}
                    <a href={samplePath(sample.id)} class="text-accent-fg hover:underline">{sample.name || sample.id}</a
                    >
                  {:else}–{/if}
                  {#if current && current !== sample?.name}
                    <span class="block text-fg-muted">Now {current}</span>
                  {/if}
                </span>
                {@render status(row.status)}
                <span class="relative text-right" title="Completed / total volumes">
                  {row.completed} <span class="text-fg-muted">/ {row.total}</span><span class="sr-only">
                    volumes completed</span
                  >
                </span>
              </div>
              {#if row.groups.length}
                <dl class="metadata divide-y divide-line-faint border-t border-line-muted">
                  {#each row.groups as group, index (index)}
                    {#if group.heading}
                      <div>
                        <dt>{group.heading}</dt>
                        <dd>
                          <dl class="flex flex-wrap gap-x-5 gap-y-1">
                            {#each group.rows as [label, value], i (i)}
                              <div class="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                                <dt>{label}</dt>
                                <dd class="whitespace-pre-wrap">{value}</dd>
                              </div>
                            {/each}
                          </dl>
                        </dd>
                      </div>
                    {:else}
                      {#each group.rows as [label, value], i (i)}
                        <div>
                          <dt>{label}</dt>
                          <dd class="whitespace-pre-wrap">{value}</dd>
                        </div>
                      {/each}
                    {/if}
                  {/each}
                </dl>
              {/if}
            </li>
          {/each}
        </ul>
      {:else}
        <p class="text-sm text-fg-muted">No tasks recorded</p>
      {/if}
    </section>

    <div class="support grid min-w-0 gap-6">
      <section>
        <header><h2>Data locations</h2></header>
        {#if raw.folders.length}
          <ul class="divide-y divide-line-faint frame-tinted text-sm">
            {#each raw.folders as place (place.key)}
              <li class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 px-3 py-2">
                <div class="flex flex-wrap items-baseline gap-x-2 wrap-anywhere">
                  <span class="font-medium">{place.name}</span>
                  <span class="text-fg-muted"
                    >{place.role === 'destination' ? 'Original' : displayName(place.role)}</span
                  >
                  <span class="ml-auto text-fg-muted"
                    >{place.count} {place.count === 1 ? 'image path' : 'image paths'}</span
                  >
                </div>
                <code class="col-start-1 text-xs wrap-anywhere text-fg-muted">{place.path}</code>
                <CopyButton text={place.path} label={'Copy ' + place.role + ' path for ' + place.name} />
              </li>
            {/each}
          </ul>
        {:else}
          <p class="text-sm text-fg-muted">No recorded paths</p>
        {/if}
      </section>

      <section>
        <header><h2>Record</h2></header>
        <RecordFields>
          <div>
            <dt>Host</dt>
            <dd>{run.host}</dd>
          </div>
          <div>
            <dt>Created</dt>
            <dd>{moment(run.created_at)}</dd>
          </div>
          <div>
            <dt>Run ID</dt>
            <dd class="flex items-center gap-2">
              <code class="min-w-0 flex-1 text-xs">{run.id}</code>
              <CopyButton text={run.id} label="Copy run ID" />
            </dd>
          </div>
          <div>
            <dt>Revision</dt>
            <dd>{run.revision}</dd>
          </div>
          <div>
            <dt>Schema</dt>
            <dd>{run.schema}</dd>
          </div>
        </RecordFields>
      </section>
    </div>
  </div>
</div>

<style>
  .details {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: start;
    gap: 1.5rem 2rem;
  }
  @container run (width >= 56rem) {
    .details {
      grid-template: 'tasks acquisition' auto 'tasks support' 1fr / minmax(0, 3fr) minmax(0, 2fr);
    }
    .tasks {
      grid-area: tasks;
    }
    .acquisition {
      grid-area: acquisition;
    }
    .support {
      grid-area: support;
    }
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 1rem;
    margin-bottom: 0.625rem;
  }
  h2 {
    font-weight: 500;
  }
  .separator {
    color: var(--fg-muted);
    padding-inline: 0.375rem;
  }
  .tasks {
    container: tasks / inline-size;
    min-width: 0;
  }
  .columns,
  .metadata > div {
    display: grid;
    gap: 0.25rem 0.75rem;
    align-items: baseline;
    grid-template-columns: 23% minmax(0, 1fr) 6.5rem 5.25rem;
    padding: 0.5rem 0.75rem;
  }
  .legend {
    font-size: var(--text-sm);
    padding-block: 0 0.375rem;
  }
  .metadata > div {
    grid-template-columns: 23% minmax(0, 1fr);
    padding-block: 0.425rem;
    overflow-wrap: anywhere;
  }
  dt {
    color: var(--fg-muted);
  }
  @container tasks (width < 30rem) {
    .columns {
      grid-template-columns: minmax(0, 1fr) 5.75rem 4.75rem;
      column-gap: 0.375rem;
    }
    .sample {
      grid-row: 2;
      grid-column: 1 / -1;
      color: var(--fg-muted);
    }
    .legend .sample {
      display: none;
    }
    .metadata > div {
      grid-template-columns: 30% minmax(0, 1fr);
    }
  }
</style>
