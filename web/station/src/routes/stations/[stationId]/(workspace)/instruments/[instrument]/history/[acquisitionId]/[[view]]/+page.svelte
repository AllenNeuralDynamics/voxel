<script lang="ts">
  import { page } from '$app/state';
  import { getInstrumentSelection, getVoxelStation, useAppBar } from '$lib/context.svelte';
  import type { AcquisitionRecord, ImageLocation, VisitRecord } from '$lib/core/records';
  import type { LogEntry } from '$lib/core/types';
  import TabLinks from '$lib/shell/TabLinks.svelte';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { Button, DropdownMenu, ObjectView, Section } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';
  import { Check, Folder } from '@voxel/kit/icons';

  const VIEWS = {
    visits: 'Volumes',
    tasks: 'Tasks',
    log: 'Log',
    state: 'State',
    config: 'Config',
    changes: 'Run → now'
  } as const;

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
  const moment = (iso: string | null): string => (iso ? `${date(new Date(iso))}, ${time(new Date(iso))}` : '–');
  const took = (from: string | null, to: string | null): string => {
    if (!from || !to) return '–';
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
  // The frames or time, then the status, end every line in the same 2 columns.
  const FRAMES = 'w-24 shrink-0 text-right tabular-nums';
  const STATUS = 'flex w-28 shrink-0 items-center justify-end gap-1.5 justify-self-end whitespace-nowrap';
  const IMAGE =
    'mt-1 grid min-h-ui-xs grid-cols-[auto_minmax(0,1fr)_--spacing(28)] items-center gap-x-2 pl-8 @[38rem]/visits:grid-cols-[--spacing(10)_minmax(--spacing(32),1fr)_--spacing(34)_--spacing(28)]';
  const runsOf = (visits: VisitRecord[]) =>
    visits.reduce<{ task: string; first: number; visits: VisitRecord[] }[]>((runs, visit, index) => {
      const last = runs.at(-1);
      if (last?.task === visit.task) last.visits.push(visit);
      else runs.push({ task: visit.task, first: index, visits: [visit] });
      return runs;
    }, []);
  const imagesOf = (visit: VisitRecord) =>
    Object.entries(visit.channels).flatMap(([channel, cameras]) =>
      Object.entries(cameras).map(([camera, image]) => ({ channel, camera, image }))
    );
  const at = (origin: { x: number; y: number }): string => `X ${Math.round(origin.x)}, Y ${Math.round(origin.y)} µm`;

  // The path copied last, shown as a check for a moment.
  let copied = $state<string | null>(null);
  let copiedTimer: ReturnType<typeof setTimeout> | undefined;
  function copyPath(key: string, path: string): void {
    void navigator.clipboard.writeText(path);
    copied = key;
    clearTimeout(copiedTimer);
    copiedTimer = setTimeout(() => (copied = null), 1500);
  }
  const logColor = (level: number): string =>
    level >= 40 ? 'text-danger-fg' : level >= 30 ? 'text-warning-fg' : level >= 20 ? 'text-fg' : 'text-fg-faint';

  const completed = $derived(record?.visits.filter((visit) => statusOf(visit) === 'completed').length ?? 0);
  const storage = $derived(
    record ? [record.storage.remote ? JSON.stringify(record.storage.remote) : null, record.folder] : []
  );
  const plan = $derived((record?.instrument_state.plan ?? []) as { id: string; metadata?: Record<string, unknown> }[]);
  const now = $derived(selection.instrument);
</script>

{#snippet status(value: string)}
  <span class="flex items-center gap-1.5 whitespace-nowrap">
    <span class={['size-2 rounded-full', STATUS_TONES[value] ?? 'bg-fg-faint']} aria-hidden="true"></span>
    {displayName(value)}
  </span>
{/snippet}

{#snippet copy(key: string, path: string)}
  <button
    type="button"
    class="grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted hover:bg-element-hover hover:text-fg"
    title="Copy path"
    aria-label="Copy path"
    onclick={() => copyPath(key, path)}
  >
    {#if copied === key}
      <Check class="size-3.5 text-success-fg" aria-hidden="true" />
    {:else}
      <Folder class="size-3.5" aria-hidden="true" />
    {/if}
  </button>
{/snippet}

{#if record}
  <div class="page-body flex h-full flex-col gap-4 pt-4 *:shrink-0">
    <div class="flex items-baseline gap-3">
      <h1 class="min-w-0 flex-1 truncate text-lg font-medium">{created ? `${date(created)}, ${time(created)}` : ''}</h1>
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
      <div class="table-labels frame-tinted">
        <table class="table-lined table-fixed">
          <tbody>
            <tr><td>Volumes</td><td class="tabular-nums">{completed} of {record.visits.length} completed</td></tr>
            <tr><td>Operator</td><td>{record.operator.name}</td></tr>
            <tr><td>Host</td><td>{record.host}</td></tr>
            <tr><td>Created</td><td class="tabular-nums">{moment(record.created_at)}</td></tr>
            <tr><td>Started</td><td class="tabular-nums">{moment(record.started_at)}</td></tr>
            <tr><td>Ended</td><td class="tabular-nums">{moment(record.ended_at)}</td></tr>
            <tr><td>Took</td><td class="tabular-nums">{took(record.started_at, record.ended_at)}</td></tr>
            <tr>
              <td>Storage</td>
              <td>
                <span class="flex items-center gap-2">
                  <span class="min-w-0 truncate font-mono">{storage.filter(Boolean).join(' ')}</span>
                  {@render copy('run', record.folder)}
                </span>
              </td>
            </tr>
            <tr><td>Revision</td><td class="tabular-nums">{record.revision}</td></tr>
            <tr><td>ID</td><td class="truncate">{record.id}</td></tr>
          </tbody>
        </table>
      </div>
    </Section>

    <TabLinks {tabs} open={tab} label="Acquisition" class="sticky -top-4 z-20 -mx-[0.8rem] h-ui-lg bg-pane" />

    {#if view === 'visits'}
      <!-- Visits sit under the task that made them, in run order; each image line holds its image's facts. -->
      <div class="@container/visits frame-tinted text-sm">
        {#each runsOf(record.visits) as run (run.first)}
          {@const last = run.first + run.visits.length}
          <section class="border-t border-line first:border-t-0">
            <h3 class="flex min-h-ui-xs items-center gap-2 px-3 pt-2 font-medium">
              <span class="min-w-0 flex-1 truncate" title={run.task}>{run.task}</span>
              <span class={[STATUS, 'font-normal text-fg-muted tabular-nums']}
                >{run.visits.length === 1 ? last : `${run.first + 1} to ${last}`}</span
              >
            </h3>
            <ol start={run.first + 1}>
              {#each run.visits as visit, place (place)}
                {@const index = run.first + place}
                {@const images = imagesOf(visit)}
                {@const ended = statusOf(visit)}
                <li class="border-t border-line-faint px-3 py-2 first:border-t-0">
                  <div class="flex min-h-ui-xs items-center gap-2">
                    <span class="w-6 shrink-0 text-fg-muted tabular-nums">{index + 1}</span>
                    <span class="min-w-0 flex-1 truncate" title={visit.profile}>{visit.profile}</span>
                    <span class={[FRAMES, 'text-fg-muted']}>{took(visit.started_at, visit.ended_at)}</span>
                    <span class={STATUS}>
                      {displayName(ended)}
                      <span
                        class={['size-2 shrink-0 rounded-full', STATUS_TONES[ended] ?? 'bg-fg-faint']}
                        aria-hidden="true"
                      ></span>
                    </span>
                  </div>
                  {#each visit.failures as failure, place (place)}
                    <p class="pl-8 text-danger-fg">{failure.msg}</p>
                  {/each}
                  {#each images as { channel, camera, image } (`${channel}/${camera}`)}
                    {@const key = `${index}/${channel}/${camera}`}
                    <div class={IMAGE}>
                      <span class="truncate" title={channel}>{channel}</span>
                      <span class="flex min-w-0 items-center gap-1">
                        <span class="truncate" title={camera}>{camera}</span>
                        {#if image.locations.length === 1}
                          {@render copy(key, whereOf(image.locations[0]))}
                        {:else if image.locations.length > 1}
                          <DropdownMenu.Root>
                            <DropdownMenu.Trigger
                              class="grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted hover:bg-element-hover hover:text-fg data-[state=open]:bg-element-hover"
                              title="Copy path"
                              aria-label="Copy path"
                            >
                              {#if copied === key}
                                <Check class="size-3.5 text-success-fg" aria-hidden="true" />
                              {:else}
                                <Folder class="size-3.5" aria-hidden="true" />
                              {/if}
                            </DropdownMenu.Trigger>
                            <DropdownMenu.Content align="start" class="max-w-[36rem]">
                              {#each image.locations as location, place (place)}
                                {@const where = whereOf(location)}
                                <DropdownMenu.Item onclick={() => copyPath(key, where)}>
                                  <span class="w-24 shrink-0 text-fg-muted">{displayName(location.role)}</span>
                                  {#if location.status}{@render status(location.status)}{/if}
                                  <span class="min-w-0 truncate font-mono [direction:rtl]" title={where}
                                    >&lrm;{where}</span
                                  >
                                </DropdownMenu.Item>
                              {/each}
                            </DropdownMenu.Content>
                          </DropdownMenu.Root>
                        {/if}
                      </span>
                      <span
                        class="col-start-2 row-start-2 text-right text-fg-faint tabular-nums @[38rem]/visits:col-start-3 @[38rem]/visits:row-start-1"
                        >{at(image.transform.origin)}</span
                      >
                      <span
                        class={[
                          STATUS,
                          'col-start-3 row-start-1 text-fg-muted tabular-nums @[38rem]/visits:col-start-4'
                        ]}
                        title={image.status ? displayName(image.status) : undefined}
                      >
                        {image.frames_collected} of {image.transform.shape[0]}
                        {#if image.status}<span class="sr-only">{displayName(image.status)}</span>{/if}
                        <span
                          class={['size-2 shrink-0 rounded-full', STATUS_TONES[image.status ?? ''] ?? 'bg-fg-faint']}
                          aria-hidden="true"
                        ></span>
                      </span>
                    </div>
                  {/each}
                </li>
              {/each}
            </ol>
          </section>
        {/each}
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
