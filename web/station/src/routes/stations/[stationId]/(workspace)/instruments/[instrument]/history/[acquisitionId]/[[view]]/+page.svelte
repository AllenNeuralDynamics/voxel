<script lang="ts">
  import { page } from '$app/state';
  import { getInstrumentSelection, getVoxelStation, useAppBar } from '$lib/context.svelte';
  import type { AcquisitionRecord, ImageLocation, VisitRecord } from '$lib/core/records';
  import type { LogEntry } from '$lib/core/types';
  import TabLinks from '$lib/shell/TabLinks.svelte';
  import { Button, ObjectView, Section } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';
  import { ChevronDown, Copy } from '@voxel/kit/icons';

  const VIEWS = {
    visits: 'Visits',
    tasks: 'Tasks',
    log: 'Log',
    state: 'State',
    config: 'Config',
    changes: 'Run → now'
  } as const;
  const TONES: Record<string, string> = {
    running: 'bg-accent-fg',
    collecting: 'bg-accent-fg',
    writing: 'bg-accent-fg',
    completed: 'bg-success-fg',
    available: 'bg-success-fg',
    failed: 'bg-danger-fg',
    interrupted: 'bg-warning-fg',
    gaps: 'bg-warning-fg',
    partial: 'bg-warning-fg'
  };

  const station = getVoxelStation();
  const selection = getInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const id = $derived(page.params.acquisitionId ?? '');
  const tabs = $derived(
    (Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((key) => ({
      key,
      label: VIEWS[key],
      href: selection.href(name, `history/${id}${key === 'visits' ? '' : `/${key}`}`)
    }))
  );
  const tab = $derived(tabs.find((found) => found.key === page.params.view) ?? tabs[0]);
  const view = $derived(tab.key);

  let record = $state<AcquisitionRecord | null>(null);
  let missing = $state(false);
  let lines = $state<LogEntry[]>([]);
  let moreLines = $state<number | null>(null);
  let open = $state<Record<number, boolean>>({});

  // While this acquisition is the newest on the feed, each of its saves reads it again.
  const live = $derived(
    station.topics.get<string>('acquisition.id') === id ? station.topics.get<number>('acquisition.revision') : 0
  );
  $effect(() => {
    void live;
    const asked = id;
    void station.loadAcquisition(asked).then(
      (found) => {
        if (asked !== id) return;
        record = found;
        missing = false;
      },
      () => {
        if (asked === id) [record, missing] = [null, true];
      }
    );
  });
  $effect(() => {
    void id;
    lines = [];
    moreLines = 0;
    open = {};
  });
  $effect(() => {
    if (view === 'log' && lines.length === 0 && moreLines === 0) reportFailure(loadLines());
  });

  async function loadLines(): Promise<void> {
    const asked = id;
    const found = await station.loadAcquisitionLog(asked, lines.at(-1)?.seq ?? 0);
    if (asked !== id) return;
    lines = [...lines, ...found.items];
    moreLines = found.next_after_seq;
  }

  const created = $derived(record ? new Date(record.created_at) : null);
  useAppBar(() => ({
    crumbs: [
      { label: 'History', href: selection.href(name, 'history') },
      { label: created ? `${date(created)}, ${time(created)}` : '' }
    ]
  }));

  const date = (at: Date): string =>
    at.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  const time = (at: Date): string => at.toLocaleTimeString([], { hour12: false });
  const moment = (iso: string | null): string => (iso ? `${date(new Date(iso))}, ${time(new Date(iso))}` : '-');
  const took = (from: string | null, to: string | null): string => {
    if (!from || !to) return '-';
    const seconds = Math.round((Date.parse(to) - Date.parse(from)) / 1000);
    return seconds < 90
      ? `${seconds} s`
      : seconds < 5400
        ? `${Math.round(seconds / 60)} min`
        : `${(seconds / 3600).toFixed(1)} h`;
  };
  const statusOf = (visit: VisitRecord): string =>
    visit.status ?? visit.result ?? (visit.started_at ? 'running' : 'pending');
  const whereOf = (location: ImageLocation): string =>
    location.kind === 'local'
      ? `${location.host}:${location.path}`
      : `${location.store}/${location.bucket}/${location.key}`;
  const logColor = (level: number): string =>
    level >= 40 ? 'text-danger-fg' : level >= 30 ? 'text-warning-fg' : level >= 20 ? 'text-fg' : 'text-fg-faint';

  const completed = $derived(record?.visits.filter((visit) => statusOf(visit) === 'completed').length ?? 0);
  const storage = $derived(
    record ? [record.storage.remote ? JSON.stringify(record.storage.remote) : null, record.storage.path] : []
  );
  const plan = $derived((record?.instrument_state.plan ?? []) as { id: string; metadata?: Record<string, unknown> }[]);
  const now = $derived(selection.instrument);
</script>

{#snippet status(value: string)}
  <span class="flex items-center gap-1.5 whitespace-nowrap">
    <span class={['size-2 rounded-full', TONES[value] ?? 'bg-fg-faint']} aria-hidden="true"></span>
    {displayName(value)}
  </span>
{/snippet}

{#if record}
  <div class="flex page-body flex-col gap-4 pt-4">
    <div class="flex items-baseline gap-3">
      <h1 class="min-w-0 flex-1 truncate text-xl">{created ? `${date(created)}, ${time(created)}` : ''}</h1>
      <span class="text-fg-muted">{@render status(record.status)}</span>
    </div>

    {#each record.failures as failure, index (index)}
      <div class="note-danger px-3 py-2 text-sm">
        <p class="text-danger-fg">{failure.msg}</p>
        <p class="font-mono text-fg-muted">
          {failure.code}{failure.loc.length > 0 ? ` at ${failure.loc.join('.')}` : ''}
        </p>
        {#if failure.detail}
          <details class="mt-1">
            <summary class="cursor-pointer text-fg-muted">Traceback</summary>
            <pre class="mt-1 overflow-x-auto font-mono text-xs whitespace-pre-wrap">{failure.detail}</pre>
          </details>
        {/if}
      </div>
    {/each}

    <Section heading="Acquisition">
      <div class="frame-tinted">
        <table class="table-lined table-fixed [&_td:first-child]:w-[10rem]">
          <tbody>
            <tr><td>Visits</td><td class="tabular-nums">{completed} of {record.visits.length} completed</td></tr>
            <tr><td>Operator</td><td>{record.operator}</td></tr>
            <tr><td>Host</td><td class="font-mono">{record.host}</td></tr>
            <tr><td>Created</td><td class="tabular-nums">{moment(record.created_at)}</td></tr>
            <tr><td>Started</td><td class="tabular-nums">{moment(record.started_at)}</td></tr>
            <tr><td>Ended</td><td class="tabular-nums">{moment(record.ended_at)}</td></tr>
            <tr><td>Took</td><td class="tabular-nums">{took(record.started_at, record.ended_at)}</td></tr>
            <tr>
              <td>Storage</td>
              <td>
                <span class="flex items-center gap-2">
                  <span class="min-w-0 truncate font-mono">{storage.filter(Boolean).join(' ')}</span>
                  <button
                    type="button"
                    class="grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted hover:bg-tint hover:text-fg"
                    title="Copy the path"
                    aria-label="Copy the path"
                    onclick={() => navigator.clipboard.writeText(record?.storage.path ?? '')}
                  >
                    <Copy class="size-3" aria-hidden="true" />
                  </button>
                </span>
              </td>
            </tr>
            <tr><td>Revision</td><td class="tabular-nums">{record.revision}</td></tr>
            <tr><td>ID</td><td class="truncate font-mono">{record.id}</td></tr>
          </tbody>
        </table>
      </div>
    </Section>

    <TabLinks {tabs} open={tab} label="Acquisition" class="-mx-[0.8rem] h-ui-lg" />

    {#if view === 'visits'}
      <div class="overflow-x-auto frame-tinted">
        <table class="table-lined w-full whitespace-nowrap">
          <thead>
            <tr>
              <th class="w-8"></th><th>Task</th><th>Profile</th><th>Status</th><th class="text-right">Frames</th>
              <th>Started</th><th class="text-right">Took</th>
            </tr>
          </thead>
          <tbody>
            {#each record.visits as visit, index (index)}
              {@const images = Object.entries(visit.channels).flatMap(([channel, cameras]) =>
                Object.entries(cameras).map(([camera, image]) => ({ channel, camera, image }))
              )}
              {@const done = visit.progress?.[0] ?? Math.min(...images.map(({ image }) => image.frames_collected))}
              {@const planned = visit.progress?.[1] ?? Math.max(...images.map(({ image }) => image.transform.shape[0]))}
              <tr class="cursor-pointer hover:bg-tint" onclick={() => (open[index] = !open[index])}>
                <td>
                  <button
                    type="button"
                    class="grid size-ui-xs place-items-center text-fg-muted"
                    aria-expanded={open[index] ?? false}
                    aria-label="Images of visit {index + 1}"
                  >
                    <ChevronDown
                      class={['size-3.5 transition-transform', !open[index] && '-rotate-90']}
                      aria-hidden="true"
                    />
                  </button>
                </td>
                <td class="font-mono">{visit.task}</td>
                <td class="font-mono">{visit.profile}</td>
                <td>{@render status(statusOf(visit))}</td>
                <td class="text-right tabular-nums">{done} of {planned}</td>
                <td class="tabular-nums">{visit.started_at ? time(new Date(visit.started_at)) : '-'}</td>
                <td class="text-right tabular-nums">{took(visit.started_at, visit.ended_at)}</td>
              </tr>
              {#if open[index]}
                <tr>
                  <td></td>
                  <td colspan="6" class="pb-3">
                    {#each visit.failures as failure, at (at)}
                      <p class="text-sm text-danger-fg">{failure.msg}</p>
                    {/each}
                    <table class="w-full text-sm">
                      <thead class="text-left text-fg-muted">
                        <tr>
                          <th class="font-normal">Channel</th><th class="font-normal">Camera</th>
                          <th class="font-normal">Status</th><th class="text-right font-normal">Frames</th>
                          <th class="text-right font-normal">Dropped</th><th class="font-normal">Size</th>
                          <th class="font-normal">Format</th>
                        </tr>
                      </thead>
                      <tbody>
                        {#each images as { channel, camera, image } (camera)}
                          <tr>
                            <td>{channel}</td>
                            <td class="font-mono">{camera}</td>
                            <td
                              >{#if image.status}{@render status(image.status)}{:else}-{/if}</td
                            >
                            <td class="text-right tabular-nums"
                              >{image.frames_collected} of {image.transform.shape[0]}</td
                            >
                            <td class="text-right tabular-nums">
                              {image.dropped.reduce((sum, frames) => sum + frames.count, 0)}
                            </td>
                            <td class="tabular-nums">{image.transform.shape.join(' × ')}</td>
                            <td>{image.format}</td>
                          </tr>
                          {#each image.locations as location, at (at)}
                            <tr class="text-fg-muted">
                              <td></td>
                              <td>{displayName(location.role)}</td>
                              <td
                                >{#if location.status}{@render status(location.status)}{/if}</td
                              >
                              <td colspan="4" class="truncate font-mono">{whereOf(location)}</td>
                            </tr>
                          {/each}
                        {/each}
                      </tbody>
                    </table>
                  </td>
                </tr>
              {/if}
            {/each}
          </tbody>
        </table>
      </div>
    {:else if view === 'tasks'}
      {#each plan as task (task.id)}
        <Section heading={task.id}>
          <ObjectView data={task.metadata ?? {}} expandDepth={2} />
        </Section>
      {:else}
        <p class="text-sm text-fg-muted">No tasks</p>
      {/each}
    {:else if view === 'log'}
      <ol class="frame-tinted py-2 font-mono text-sm">
        {#each lines as line (line.seq)}
          <li class="grid grid-cols-[5rem_minmax(0,1fr)_auto] gap-3 px-3 hover:bg-tint">
            <time class="text-fg-faint" datetime={line.emitted_at} title="Recorded {moment(line.recorded_at)}"
              >{time(new Date(line.emitted_at))}</time
            >
            <span class={['whitespace-pre-wrap', logColor(line.level)]}>{line.message}</span>
            <span class="max-w-48 truncate text-fg-faint">{line.logger}</span>
          </li>
        {:else}
          <li class="px-3 font-sans text-fg-muted">No log lines</li>
        {/each}
      </ol>
      {#if moreLines}
        <Button variant="secondary" size="sm" class="self-start" onclick={() => reportFailure(loadLines())}
          >Show more</Button
        >
      {/if}
    {:else if view === 'state'}
      <ObjectView data={record.instrument_state} expandDepth={1} />
    {:else if view === 'config'}
      <ObjectView data={record.instrument_config} expandDepth={1} />
    {:else}
      <Section heading="State">
        <ObjectView data={now?.state.value ?? {}} baseline={record.instrument_state} changesOnly />
      </Section>
      <Section heading="Config">
        <ObjectView data={now?.config ?? {}} baseline={record.instrument_config} changesOnly />
      </Section>
    {/if}
  </div>
{:else if missing}
  <p class="page-body pt-4 text-sm text-fg-muted">No such acquisition</p>
{/if}
