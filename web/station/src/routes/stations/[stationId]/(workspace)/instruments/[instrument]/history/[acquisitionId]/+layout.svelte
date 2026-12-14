<script lang="ts">
  import { page } from '$app/state';
  import { getInstrumentSelection, getVoxelStation, useAppBar } from '$lib/context.svelte';
  import type { AcquisitionRecord } from '$lib/core/records';
  import { folderOf, statusOf } from '$lib/core/records';
  import type { SpimTask } from '$lib/core/spim.svelte';
  import type { ExperimentChoice } from '$lib/core/types';
  import TabLinks from '$lib/shell/TabLinks.svelte';
  import FactTable from '$lib/ui/FactTable.svelte';
  import StatusLabel from '$lib/ui/StatusLabel.svelte';
  import { date, moment, time, took } from '$lib/ui/time';
  import { CopyButton, IssueMessage } from '@voxel/kit';

  import type { LayoutProps } from './$types';
  import { setShownAcquisition } from './acquisition';

  let { children }: LayoutProps = $props();

  // Each tab answers 1 question: where each image is and whether it is complete, what each task imaged, how the
  // instrument was set up, what happened, and the record as it is saved. The run's errors sit above the tabs, so the
  // tabs are the same for every run. Images is the first tab, at the acquisition's own address.
  const VIEWS = { images: 'Images', tasks: 'Tasks', settings: 'Settings', log: 'Log', record: 'Record' } as const;

  const station = getVoxelStation();
  const selection = getInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const id = $derived(page.params.acquisitionId ?? '');
  const tabs = $derived(
    (Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((key, index) => ({
      key,
      label: VIEWS[key],
      href: selection.href(name, `history/${id}${index === 0 ? '' : `/${key}`}`)
    }))
  );
  const tab = $derived(tabs.find((found) => page.route.id?.endsWith(`/${found.key}`)) ?? tabs[0]);

  let record = $state<AcquisitionRecord | null>(null);
  let missing = $state(false);
  setShownAcquisition({
    get record() {
      return record as AcquisitionRecord;
    }
  });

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

  // The page above the tabs: the title, the errors, and the summary.
  const created = $derived(record ? new Date(record.created_at) : null);
  useAppBar(() => ({
    crumbs: [
      { label: 'History', href: selection.href(name, 'history') },
      { label: created ? `${date(created)}, ${time(created)}` : '' }
    ]
  }));
  const completed = $derived(record?.visits.filter((visit) => statusOf(visit) === 'completed').length ?? 0);
  const folder = $derived(record ? folderOf(record) : '');
  const plan = $derived((record?.instrument_state.plan ?? []) as SpimTask[]);
  const experiment = $derived(record?.instrument_state.experiment as ExperimentChoice | undefined);
  const specimens = $derived([...new Set(plan.flatMap((task) => task.specimen?.name ?? []))]);
  // The errors, cut at 6 lines until "Show all": an error's text can be long. Clipped is whether text is cut off.
  let problemsOpen = $state(false);
  let problemsClipped = $state(false);
  const watchClipped = (list: HTMLElement): (() => void) => {
    const observer = new ResizeObserver(() => (problemsClipped = list.scrollHeight > list.clientHeight + 1));
    observer.observe(list);
    return () => observer.disconnect();
  };
  // Each error 1 time: a volume's own, then the acquisition's.
  const problems = $derived([
    ...(record?.visits ?? []).flatMap((visit, index) => visit.failures.map((issue) => ({ issue, volume: index }))),
    ...(record?.failures ?? []).map((issue) => ({ issue, volume: null }))
  ]);
</script>

<!-- What went wrong, next to whether it worked. The first volume error ends a run, so the list is short. -->
{#snippet problemList()}
  <div class="frame-tinted text-sm text-danger-fg">
    <ul
      id="run-problems"
      class={[!problemsOpen && 'max-h-[6lh] overflow-hidden', !problemsOpen && problemsClipped && 'mask-b-from-60%']}
      {@attach watchClipped}
    >
      {#each problems as { issue, volume }, index (index)}
        {@const href = selection.href(name, `history/${id}#volume-${volume}`)}
        <li class="border-t border-line-faint px-3 py-2 first:border-t-0">
          <IssueMessage {issue} place={volume === null ? null : { label: `Volume ${volume}`, href }} />
        </li>
      {/each}
    </ul>
    {#if problemsClipped || problemsOpen}
      <button
        type="button"
        class="w-full cursor-pointer border-t border-line-faint px-3 py-1 text-left text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
        aria-expanded={problemsOpen}
        aria-controls="run-problems"
        onclick={() => (problemsOpen = !problemsOpen)}>{problemsOpen ? 'Show less' : 'Show all'}</button
      >
    {/if}
  </div>
{/snippet}

<!-- Did it work, what is it, and where is the data. -->
{#snippet summary(run: AcquisitionRecord)}
  <FactTable>
    <tr><td>Volumes</td><td class="tabular-nums">{completed} of {run.visits.length} completed</td></tr>
    <tr><td>Experiment</td><td class="truncate">{experiment?.name ?? '–'}</td></tr>
    <tr><td>Specimens</td><td class="truncate">{specimens.join(', ') || '–'}</td></tr>
    <tr><td>Operator</td><td>{run.operator.name}</td></tr>
    <tr><td>Started</td><td class="tabular-nums">{moment(run.started_at)}</td></tr>
    <tr><td>Took</td><td class="tabular-nums">{took(run.started_at, run.ended_at)}</td></tr>
    <tr>
      <td>Data</td>
      <td>
        <span class="flex items-center gap-2">
          <span class="min-w-0 font-mono wrap-anywhere">{folder}</span>
          <CopyButton text={folder} label="Copy path" />
        </span>
      </td>
    </tr>
  </FactTable>
{/snippet}

{#if record}
  <div class="page-body flex h-full flex-col gap-4 *:shrink-0">
    <div class="flex items-baseline gap-3">
      <h1 class="page-title min-w-0 flex-1 truncate">{created ? `${date(created)}, ${time(created)}` : ''}</h1>
      <span class="text-fg-muted"><StatusLabel value={record.status} /></span>
    </div>

    {#if problems.length > 0}{@render problemList()}{/if}
    {@render summary(record)}

    <!-- 1 step closer to the tab's content than the page's other gaps. It sticks above page-body's top room (pt-3). -->
    <TabLinks
      {tabs}
      open={tab}
      label="Acquisition"
      class="sticky -top-3 z-20 mx-[-0.8rem] -mt-2 -mb-1 h-ui-lg bg-pane"
    />

    <!-- The tab's page; the layout shows it only once the record is loaded. -->
    {@render children()}
  </div>
{:else if missing}
  <p class="page-body text-sm text-fg-muted">No such acquisition</p>
{/if}
