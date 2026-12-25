<script lang="ts">
  import { estimatedEnd, isLive } from '$lib/models/acquisition';
  import { interval } from '$lib/ui/acquisition';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { moment, took } from '$lib/ui/time';
  import { displayName } from '@voxel/kit/format';
  import { ChevronRight } from '@voxel/kit/icons';

  import { useRun } from './run.svelte';
  import { progressLabel, sequenceIndex, volumeStrip, stepVolume } from './volumes';
  const run = useRun();
  const { selection } = run;
  const { current: selected, results } = $derived(selection);
  const { progress: item, record, report, issues } = $derived(run.acquisition);
  const live = $derived(isLive(item));
  const visits = $derived(record.visits);
  const reports = $derived(report.visits);
  const spans = $derived(volumeStrip(visits, reports, results.matching));
  const estimate = $derived(estimatedEnd(item, run.now));
  const duration = $derived(took(item.started_at, live ? run.now.toISOString() : record.ended_at));
  const timing = $derived(interval(record, run.now, estimate));
  const index = $derived(selected.volume?.index);
  const task = $derived(selected.kind === 'task' ? selected.group?.task : undefined);
  const label = $derived(index !== undefined ? 'Volume ' + index : (task ?? ''));
  const anchor = $derived(index ?? selected.group?.volumes[0]?.index ?? results.order[0]);
  let hover = $state<number>();
  let dragging = $state<number>();
  function describe(i: number) {
    return (
      visits[i].task +
      ' / Volume ' +
      i +
      ', ' +
      displayName(reports[i].status) +
      (results.matching.has(i) ? '' : ', filtered out')
    );
  }
  function position(i: number) {
    return ((i + 0.5) / visits.length) * 100 + '%';
  }
  function move(event: PointerEvent & { currentTarget: HTMLElement }) {
    if (!event.isPrimary) return;
    const box = event.currentTarget.getBoundingClientRect();
    hover = sequenceIndex((event.clientX - box.left) / box.width, visits.length);
    if (
      dragging === event.pointerId &&
      hover !== undefined &&
      results.matching.has(hover) &&
      (hover !== index || event.type === 'pointerdown')
    )
      selection.selectVolume(hover);
  }
  function release() {
    dragging = undefined;
    hover = undefined;
  }
  function step(event: KeyboardEvent) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    let next: number | undefined;
    switch (event.key) {
      case 'ArrowRight':
      case 'ArrowUp':
        next = stepVolume(results.order, selected, 1);
        break;
      case 'ArrowLeft':
      case 'ArrowDown':
        next = stepVolume(results.order, selected, -1);
        break;
      case 'Home':
        next = results.order[0];
        break;
      case 'End':
        next = results.order.at(-1);
        break;
      default:
        return;
    }
    event.preventDefault();
    hover = undefined;
    if (next !== undefined) selection.selectVolume(next);
  }
</script>

<section class="border-t border-line px-inset py-2.5 text-sm tabular-nums" aria-label="Acquisition sequence">
  <div class="flex flex-wrap items-baseline justify-between gap-x-inset gap-y-1">
    <h2 class="text-base leading-tight font-medium">
      {#if issues.length}
        <button
          type="button"
          class="flex items-center gap-1 hover:underline"
          aria-label={displayName(item.status) + ', show recorded issues in History'}
          title="Show run history"
          onclick={() => run.visit('history')}
        >
          {displayName(item.status)}<ChevronRight class="size-3.5" aria-hidden="true" />
        </button>
      {:else}
        {displayName(item.status)}
      {/if}
    </h2>
    <div class="flex flex-wrap items-baseline justify-between gap-x-inset text-fg-muted">
      <span title={estimate ? 'Estimated end ' + moment(estimate.toISOString()) : undefined}>{timing}</span>
      {#if record.started_at && (live || record.ended_at)}<span>{duration}{live ? ' elapsed' : ''}</span>{/if}
    </div>
  </div>
  {#if visits.length}
    <div
      role="slider"
      aria-label="Volume sequence"
      tabindex={results.order.length ? 0 : -1}
      aria-disabled={!results.order.length}
      aria-valuemin={0}
      aria-valuemax={visits.length - 1}
      aria-valuenow={anchor ?? 0}
      aria-valuetext={index !== undefined ? describe(index) : task ? 'Task ' + task : 'No matching volumes'}
      class="sequence relative flex h-ui-sm touch-none items-center rounded-sm select-none focus-visible:outline-1 focus-visible:outline-focus"
      class:enabled={!!results.order.length}
      onkeydown={step}
      onpointerdown={(event) => {
        if (event.button !== 0 || !event.isPrimary || !results.order.length) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        dragging = event.pointerId;
        move(event);
      }}
      onpointermove={move}
      onpointerleave={() => {
        if (dragging === undefined) hover = undefined;
      }}
      onlostpointercapture={release}
      onpointercancel={release}
      onpointerup={release}
    >
      <div aria-hidden="true" class="pointer-events-none relative h-2 w-full" style:--step={100 / visits.length + '%'}>
        {#each spans as span (span.start)}
          {@const planned = ['skipped', 'pending', 'cancelled'].includes(span.status)}
          <span
            class="segment absolute inset-y-0"
            style:left={(span.start / visits.length) * 100 + '%'}
            style:width={(span.count / visits.length) * 100 + '%'}
            class:boundary={span.boundary}
            class:separate={span.start > 0 && visits.length <= 96}
            class:muted={!span.matched || (task !== undefined && span.task !== task)}
          >
            <span
              class={[
                'block h-full min-w-px rounded-[1px]',
                planned ? 'bg-track' : ['bg-current', STATUS_TONES[span.status]]
              ]}
            ></span>
          </span>
        {/each}
        {#if index !== undefined}
          <span
            class="marker absolute -inset-y-0.5 w-0.5 -translate-x-1/2 rounded-xs bg-fg ring-1 ring-pane"
            style:left={position(index)}
          ></span>
        {/if}
      </div>
      {#if hover !== undefined && visits[hover]}
        <span
          class="pointer-events-none absolute bottom-full z-10 max-w-full -translate-x-1/2 truncate frame-floating bg-floating px-2 py-1 text-xs"
          style:left={'clamp(min(9rem, 50%), ' + position(hover) + ', max(50%, 100% - 9rem))'}
          aria-hidden="true">{describe(hover)}</span
        >
      {/if}
    </div>
  {/if}
  <div class="flex min-w-0 items-baseline justify-between gap-3 leading-tight">
    <span class="shrink-0 text-fg-muted">{progressLabel(item)}</span>
    {#if label}<span class="truncate font-medium" title={label}>{label}</span>{/if}
  </div>
</section>

<style>
  .enabled {
    cursor: ew-resize;
  }
  .segment.separate {
    padding-left: min(2px, 0.32%);
  }
  .segment.boundary {
    padding-left: min(5px, 0.7%, calc(var(--step) * 0.4));
  }
  .segment.muted {
    opacity: 0.28;
  }
  .marker::after {
    content: '';
    position: absolute;
    top: 100%;
    left: 50%;
    transform: translateX(-50%);
    border: 4px solid transparent;
    border-top-width: 0;
    border-bottom-color: var(--fg);
  }
</style>
