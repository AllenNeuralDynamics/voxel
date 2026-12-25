<script lang="ts">
  import { tick, untrack } from 'svelte';

  import { page } from '$app/state';
  import type { SpecimenAxis } from '$lib/models/instrument/config';
  import type { SpimTask, Task } from '$lib/models/instrument/plan';
  import { OUTLINE_LABELS } from '$lib/ui/acquisition';
  import FactTable from '$lib/ui/FactTable.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { Breadcrumb, Button } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { ChevronRight } from '@voxel/kit/icons';

  import { volumeIndex } from '../navigation';
  import { useRun } from './run.svelte';
  import VolumeDetails from './VolumeDetails.svelte';
  import VolumeList from './VolumeList.svelte';
  import { navigate, stepVolume, type Choice } from './volumes';

  const run = useRun();
  const acquisition = $derived(run.acquisition);
  const { selection } = run;
  const { current: selected, results, browsing, filtered } = $derived(selection);
  const group = $derived(selected.group);
  const task = $derived(acquisition.plan.find((t) => t.id === group?.task));
  const metadataType = $derived(acquisition.metadata);
  const scanAxis = $derived(acquisition.scanAxis);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const span = (values: number[]): string =>
    `${unit.format(Math.min(...values))} to ${unit.format(Math.max(...values))} ${unit.label}`;
  // A task's rows: its specimen, region and overlap, then each metadata field, with "–" when it has no value.
  const factsOf = (task: Task & Partial<SpimTask>): [string, unknown][] => {
    const points = task.region?.outline.points ?? [];
    const axes = [...new Set(points.flatMap((point) => Object.keys(point) as SpecimenAxis[]))];
    return [
      ['Sample', task.sample?.name ?? '–'],
      ['Outline', task.region ? OUTLINE_LABELS[task.region.outline.kind] : '–'],
      ...axes.map((axis): [string, string] => {
        const values = points.flatMap((point) => point[axis] ?? []);
        return [axis.toUpperCase(), values.length === points.length ? span(values) : '–'];
      }),
      ...(scanAxis && task.region ? [[scanAxis.toUpperCase(), span(task.region.bounds)] as [string, string]] : []),
      [
        'Overlap',
        Object.entries(task.overlap ?? {})
          .map(([axis, value]) => `${axis.toUpperCase()} ${value}`)
          .join(', ') || '–'
      ],
      ...Object.entries(task.metadata ?? {}).map(([field, value]): [string, unknown] => [
        metadataType?.body.properties?.[field]?.title ?? displayName(field),
        value === '' || value == null ? '–' : value
      ])
    ];
  };

  const count = $derived(results.matching.size.toLocaleString());
  const qualifier = $derived(results.matching.size === 1 ? ' match' : ' matches');
  let panel = $state<HTMLElement>();
  let details = $state<HTMLElement>();
  // Editing the list query must not replay a previous volume jump.
  const fragment = $derived(page.url.hash);
  $effect(() => {
    const hash = fragment;
    untrack(() => {
      const index = volumeIndex(hash, acquisition.volumes.length);
      if (index !== undefined) void inspect({ kind: 'volume', index }, false);
    });
  });
  async function browse() {
    selection.browse();
    await tick();
    const row = panel?.querySelector<HTMLElement>('[data-navigator][aria-pressed=true]');
    (row ?? panel?.querySelector<HTMLElement>('[data-inspector-focus]'))?.focus({ preventScroll: true });
  }

  async function inspect(choice: Choice, focus = true) {
    selection.inspect(choice);
    await tick();
    if (details) details.scrollTop = 0;
    if (focus) panel?.querySelector<HTMLElement>('[data-inspector-focus]')?.focus({ preventScroll: true });
  }

  function neighbour(direction: 1 | -1): Choice | undefined {
    if (selected.kind === 'task') return navigate(results.groups, selected, direction === 1 ? 'ArrowDown' : 'ArrowUp');
    const index = stepVolume(results.order, selected, direction);
    return index === undefined ? undefined : { kind: 'volume', index };
  }
  const previous = $derived(neighbour(-1));
  const next = $derived(neighbour(1));
  const noun = $derived(selected.kind === 'task' ? 'task' : 'volume');

  function backToList(event: KeyboardEvent) {
    if (event.key !== 'ArrowLeft' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    void browse();
  }
</script>

<div class="grid h-full grid-cols-1 grid-rows-[auto_minmax(0,1fr)]" bind:this={panel}>
  {#if browsing}
    <VolumeList open={inspect} />
  {:else if group}
    <header class="flex h-app-bar items-center justify-between gap-2 border-b border-line-muted px-inset">
      <Breadcrumb.Root aria-label="Volume navigation" class="min-w-0" onkeydown={backToList}>
        <Breadcrumb.List class="gap-1.5 text-base">
          <Breadcrumb.Item class="shrink-0">
            <button
              type="button"
              class="h-ui-md hover:text-fg hover:underline"
              title={filtered ? count + qualifier : undefined}
              onclick={browse}
            >
              Volumes
            </button>
          </Breadcrumb.Item>
          <Breadcrumb.Separator>/</Breadcrumb.Separator>
          {#if selected.volume}
            <Breadcrumb.Item>
              <button
                type="button"
                class="h-ui-md truncate hover:text-fg hover:underline"
                title={group.task}
                onclick={() => inspect({ kind: 'task', task: group.task })}
              >
                {group.task}
              </button>
            </Breadcrumb.Item>
            <Breadcrumb.Separator>/</Breadcrumb.Separator>
          {/if}
          <Breadcrumb.Item class={selected.volume ? 'shrink-0' : 'min-w-0'}>
            <h2
              tabindex="-1"
              data-inspector-focus
              aria-current="page"
              class="truncate font-medium text-fg outline-none"
              title={selected.volume ? undefined : group.task}
            >
              {selected.volume ? 'Volume ' + selected.volume.index : group.task}
            </h2>
          </Breadcrumb.Item>
        </Breadcrumb.List>
      </Breadcrumb.Root>
      <div class="-mr-1.5 flex shrink-0 items-center gap-1">
        <Button
          variant="quiet"
          size="icon-sm"
          aria-label={'Previous ' + noun}
          title={'Previous ' + noun}
          disabled={!previous}
          onclick={() => previous && selection.pick(previous)}
        >
          <ChevronRight aria-hidden="true" class="size-4 rotate-180" />
        </Button>
        <Button
          variant="quiet"
          size="icon-sm"
          aria-label={'Next ' + noun}
          title={'Next ' + noun}
          disabled={!next}
          onclick={() => next && selection.pick(next)}
        >
          <ChevronRight aria-hidden="true" class="size-4" />
        </Button>
      </div>
    </header>
    <div class="relative col-start-1 row-start-2 min-h-0 overflow-auto" bind:this={details}>
      {#if selected.volume}
        <VolumeDetails volume={selected.volume} />
      {:else}
        <div class="task grid grid-cols-1 items-start text-sm tabular-nums">
          <div class="grid min-w-0 gap-4 p-inset">
            <dl>
              <dt>Profiles</dt>
              <dd class="flex flex-wrap gap-x-3">
                {#each new Set( [...group.volumes.map((v) => v.visit.profile), ...(task?.profiles ?? [])] ) as name (name)}
                  <a class="text-accent-fg hover:underline" href={run.href({ profile: name })}>
                    {run.profileLabel(name)}
                  </a>
                {:else}–{/each}
              </dd>
              <dt>Volumes</dt>
              <dd>{group.volumes.length.toLocaleString()}</dd>
              <dt>Images</dt>
              <dd>
                {group.volumes.reduce((n, v) => n + v.images.length, 0).toLocaleString()}
              </dd>
            </dl>
            {#if task}<FactTable rows={factsOf(task)} />{/if}
          </div>
          {#if group.volumes.length}
            <VolumeList open={inspect} within={group} />
          {:else}
            <p class="px-inset text-fg-muted">No volumes in this task</p>
          {/if}
        </div>
      {/if}
    </div>
  {/if}
</div>

<style>
  @container inspector (width >= 38rem) {
    .task {
      grid-template-columns: minmax(15rem, 0.85fr) minmax(21rem, 1.15fr);
    }
  }
  dl {
    display: grid;
    grid-template-columns: minmax(5.5rem, max-content) minmax(0, 1fr);
    align-items: baseline;
    gap: 0.65rem 0.75rem;
  }
  dt {
    color: var(--fg-muted);
  }
  dd {
    overflow-wrap: anywhere;
  }
</style>
