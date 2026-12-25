<script lang="ts">
  import type { Volume } from '$lib/models/acquisition';
  import { geometryGroups, geometryOf } from '$lib/models/geometry';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { Prefs } from '$lib/ui/prefs';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { moment, time, took } from '$lib/ui/time';
  import { Button } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { ChevronDown, Move3d } from '@voxel/kit/icons';
  import { layoutPrefs } from '@voxel/kit/pane';

  import { RUNS } from '../navigation';
  import ImageList from './ImageList.svelte';
  import { useRun } from './run.svelte';
  import { noImages } from './volumes';

  let { volume }: { volume: Volume } = $props();
  const run = useRun();

  const status = $derived(volume.report.status);
  const visit = $derived(volume.visit);
  const end = $derived(visit.ended_at ?? (status === 'running' ? run.now.toISOString() : undefined));

  function duration(start: string, end: string) {
    const seconds = Math.max(0, Math.round((Date.parse(end) - Date.parse(start)) / 1000));
    if (seconds < 60) return seconds + ' s';
    if (seconds >= 3600) return took(start, end);
    return Math.floor(seconds / 60) + ' min ' + String(seconds % 60).padStart(2, '0') + ' s';
  }

  const id = $props.id();
  const transformOpen = layoutPrefs.pref(RUNS.preferenceKey + '-transform', false);
  const expanded = $derived(transformOpen.get());
  const groups = $derived(geometryGroups(volume.images));
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const distance = (n: number) => (Number.isInteger(n * 1000) ? n.toFixed(3) : String(n));
  const signed = (n: number) => (n === 0 ? '0' : (n > 0 ? '+' : '−') + distance(Math.abs(n)));
  const xyz = ['X', 'Y', 'Z'];
  const arrayAxes = ['Column', 'Row', 'Frame'];
</script>

{#snippet property(label: string, units: string, axes: string[], values: (number | string)[])}
  <div>
    <div class="mb-1 flex justify-between text-fg-muted">
      <span>{label}</span><span>{units}</span>
    </div>
    <dl
      class="fields grid min-h-ui-sm items-center overflow-x-auto rounded-sm bg-tint"
      class:array={axes === arrayAxes}
      aria-label={label + ', ' + units}
    >
      {#each axes as axis, i (axis)}
        <div class="flex items-baseline justify-between gap-1">
          <dt class="text-xs text-fg-muted">{axis}</dt>
          <dd>{values[i]}</dd>
        </div>
      {/each}
    </dl>
  </div>
{/snippet}

{#snippet geometrySection()}
  <header class="flex h-(--section-heading) items-center justify-between gap-2">
    <h3 class="text-base font-medium">Geometry</h3>
    <Button
      variant="quiet"
      size="sm"
      class="-mr-1.5 text-sm aria-expanded:bg-tint"
      aria-expanded={expanded}
      aria-controls={expanded ? groups.map((_, i) => id + '-transform-' + i).join(' ') : undefined}
      onclick={() => transformOpen.set(!expanded)}
    >
      <Move3d class="size-3.5" aria-hidden="true" />
      Transform
      <ChevronDown class={['size-3', expanded && 'rotate-180']} aria-hidden="true" />
    </Button>
  </header>
  {#each groups as { cameras, transform }, i (cameras[0])}
    {@const geometry = geometryOf(transform)}
    {@const axes = geometry.aligned ? xyz : arrayAxes}
    <div class="group grid gap-2">
      {#if groups.length > 1}
        <h4 class="font-medium wrap-anywhere">{cameras.join(', ')}</h4>
      {/if}
      {@render property('First pixel', unit.label, xyz, geometry.position.map(unit.format))}
      {@render property('Dimensions', 'px', axes, geometry.pixels)}
      {@render property(
        'Sampling',
        'µm',
        axes,
        geometry.sampling.map((n) => distance(Number(n.toPrecision(5))))
      )}
      {#if expanded}
        {@const name = groups.length === 1 ? 'All images' : cameras.join(', ')}
        <div class="mt-1 min-w-0" id={id + '-transform-' + i}>
          <div class="mb-1 flex items-baseline justify-between gap-2 text-fg-muted">
            <span>Specimen displacement</span>
            <span class="shrink-0">µm per step</span>
          </div>
          <div class="overflow-x-auto rounded-sm bg-tint">
            <table class="table-lined text-right" aria-label={name + ', specimen displacement in µm per step'}>
              <thead>
                <tr>
                  <th class="text-left" scope="col">Step</th>
                  {#each xyz as axis (axis)}<th class="text-right" scope="col">{axis}</th>{/each}
                </tr>
              </thead>
              <tbody>
                {#each arrayAxes as label, row (label)}
                  {@const step = transform.steps[2 - row]}
                  <tr>
                    <th class="border-t border-line-faint text-left" scope="row">{label}</th>
                    {#each [step.x, step.y, step.z] as value, axis (axis)}
                      <td class:text-fg-muted={value === 0}>{signed(value)}</td>
                    {/each}
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        </div>
      {/if}
    </div>
  {/each}
{/snippet}

<div class="inspection text-sm tabular-nums">
  <section class="scan relative min-w-0 border-b border-line-muted px-inset">
    <h3 class="text-base font-medium @max-[55rem]/run:sr-only">Scan</h3>
    <span class={['outcome', status === 'completed' ? 'text-fg-muted' : STATUS_TONES[status]]}>
      {#if visit.failures.length}
        <a
          href={run.href('history', '#issue-volume-' + volume.index)}
          class="hover:underline"
          title="View recorded issues in History">{displayName(status)}</a
        >
      {:else}
        {displayName(status)}
      {/if}
    </span>
    <dl>
      <dt class="@max-[38rem]/run:sr-only">Profile</dt>
      <dd>
        <a
          class="block truncate text-accent-fg hover:underline"
          title={visit.profile}
          href={run.href({ profile: visit.profile })}>{run.profileLabel(visit.profile)}</a
        >
      </dd>
      <dt class="@max-[38rem]/run:sr-only">Started</dt>
      <dd>
        {#if visit.started_at}
          <time datetime={visit.started_at} title={moment(visit.started_at)}>{time(new Date(visit.started_at))}</time>
        {:else}–{/if}
      </dd>
      <dt class="@max-[38rem]/run:sr-only">Duration</dt>
      <dd>{visit.started_at && end ? duration(visit.started_at, end) : '–'}</dd>
    </dl>
  </section>
  {#if volume.images.length}
    <ImageList {volume} />
    <section class="geometry min-w-0 px-inset pb-2.5">
      {@render geometrySection()}
    </section>
  {:else}
    <p class="col-span-full p-inset text-fg-muted">{noImages(status)}</p>
  {/if}
</div>

<style>
  .inspection {
    --section-heading: 3rem;
    --image-row: 2.35rem;
    --property-label: 6rem;
    display: grid;
    grid-template-columns: minmax(0, 1fr);
  }
  .scan {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    padding-block: 0.3rem 0.85rem;
  }
  .scan h3 {
    line-height: 2.25rem;
  }
  .scan dl {
    grid-column: 1 / -1;
    grid-template-columns: var(--property-label) minmax(0, 1fr);
    display: grid;
    align-items: baseline;
    gap: 0.4rem 0.75rem;
  }
  .scan dt {
    color: var(--fg-muted);
  }
  .scan dd {
    overflow-wrap: anywhere;
  }
  .geometry {
    border-top: 1px solid var(--line-muted);
  }

  /* Below the canvas, keep Scan on one line even when Geometry stacks below Images. */
  @container run (width < 55rem) {
    .inspection {
      --section-heading: 2.65rem;
      --image-row: var(--ui-sm);
      --property-label: 4.75rem;
    }
    .scan {
      min-height: var(--ui-lg);
      gap: 1.15rem;
      padding-block: 0;
      white-space: nowrap;
    }

    .scan .outcome {
      order: 1;
    }
    .scan dl {
      grid-column: 1;
      grid-template-columns: auto minmax(0, max-content) repeat(4, auto);
      align-items: center;
      justify-content: start;
      column-gap: 0.5rem;
    }
    .scan dt:not(:first-child) {
      margin-left: 0.75rem;
    }
  }

  @container run (width < 38rem) {
    .scan dl {
      grid-template-columns: minmax(0, max-content) auto auto;
      column-gap: 1rem;
    }
  }

  @container inspector (width >= 38rem) {
    .inspection {
      height: 100%;
      grid-template-columns: minmax(0, 1.03fr) minmax(0, 1fr);
      grid-template-rows: auto minmax(0, 1fr);
    }
    .geometry {
      min-height: 0;
      overflow-y: auto;
      border-top: 0;
      border-left: 1px solid var(--line-muted);
    }
  }
  .group {
    container-type: inline-size;
  }
  .group + .group {
    margin-top: 1.3rem;
  }
  .fields {
    grid-template-columns: repeat(3, minmax(max-content, 1fr));
  }
  .fields > div {
    padding-inline: 0.65rem;
  }
  .fields > div + div {
    border-left: 1px solid var(--line);
  }
  @container (width < 22rem) {
    .fields > div {
      padding-inline: 0.45rem;
    }
    .array {
      padding-block: 0.25rem;
    }
    .array > div {
      flex-direction: column;
      align-items: center;
      gap: 0;
    }
  }
  th,
  td {
    padding: 0.3rem 0.65rem;
  }
</style>
