<script lang="ts">
  import { SPECIMEN_AXES, type Span, type SpecimenAxis } from '$lib/models/instrument/config';
  import { SpimSession } from '$lib/models/instrument/spim.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import { useStation } from '$lib/ui/shell/context';
  import { ContextMenu } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';

  import { SPATIAL_UNITS, type SpatialUnit } from './units';

  let { ranges }: { ranges: boolean } = $props();

  const id = $props.id();
  const station = useStation();
  const session = $derived(station.session);
  const stage = $derived(session?.stage);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const coverage = $derived(ranges ? station.sessionOf(SpimSession)?.plan.coverage() : undefined);
  const locked = $derived(station.feed.state !== 'connected' || session?.activity('acquisition') !== undefined);
  const fields = $state<Partial<Record<SpecimenAxis, HTMLInputElement>>>({});
  let draft = $state.raw<{
    axis: SpecimenAxis;
    text: string;
    unit: SpatialUnit;
  }>();
  let hover = $state.raw<{ axis: SpecimenAxis; value: number }>();
  let menuAt = $state<number>();

  // The other window can change the distance preference while this one has focus.
  $effect(() => {
    if (draft && (draft.unit !== unit || locked || stage?.position[draft.axis] === undefined)) draft = undefined;
  });

  // Both controls edit one proposal. Only Enter can submit the validated number field.
  function keydown(event: KeyboardEvent & { currentTarget: HTMLInputElement }, axis: SpecimenAxis) {
    if (event.key === 'Escape') {
      event.currentTarget.blur();
      return;
    }
    if (event.key !== 'Enter' || event.isComposing || event.repeat) return;
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    if (!stage || locked || draft?.axis !== axis || draft.unit !== unit) return;
    const input = fields[axis];
    if (!input || input.disabled || !input.reportValidity()) return;
    const value = input.valueAsNumber * unit.input.displayScale;
    event.currentTarget.blur();
    if (Number.isFinite(value) && value !== stage.position[axis]) {
      reportFailure(stage.move({ [axis]: value }), {
        title: `Move stage ${axis.toUpperCase()}`
      });
    }
  }

  function propose(axis: SpecimenAxis, value: number) {
    if (locked || fields[axis]?.disabled) return;
    hover = undefined;
    draft = { axis, text: unit.format(value), unit };
  }

  function atPointer(event: MouseEvent & { currentTarget: HTMLElement }, [low, high]: Span) {
    const rect = event.currentTarget.getBoundingClientRect();
    const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    const step = unit.input.step;
    const steps = (high - low) / step;
    return low + Math.min(Math.floor(steps), Math.round(fraction * steps)) * step;
  }

  function percent(value: number, [low, high]: Span) {
    return Math.max(0, Math.min(100, ((value - low) / (high - low)) * 100));
  }

  function describe([low, high]: Span) {
    return `${+unit.format(low)} – ${+unit.format(high)} ${unit.label}`;
  }

  function rangeLabel(name: string, limits: Span, specimen: Span | undefined, planned: Span[]) {
    const parts = [`${name} travel ${describe(limits)}`];
    if (specimen) parts.push(`specimen ${describe(specimen)}`);
    if (planned.length) parts.push(`planned ${planned.map(describe).join(', ')}`);
    return parts.join(', ');
  }
</script>

{#snippet band(span: Span, limits: Span, planned: boolean)}
  {#if span[1] >= limits[0] && span[0] <= limits[1]}
    <span
      class={['absolute min-w-px rounded-full', planned ? 'h-1.5 bg-accent-fg' : 'h-1 bg-fg-faint']}
      style:left="{percent(span[0], limits)}%"
      style:right="{100 - percent(span[1], limits)}%"
      title="{planned ? 'Planned' : 'Specimen'} {describe(span)}"
    ></span>
  {/if}
{/snippet}

{#if stage}
  <section
    aria-label={ranges ? 'Stage position and travel' : 'Stage position'}
    class="grid grid-cols-3 gap-x-[clamp(0.75rem,3%,1.75rem)] border-t border-line-muted bg-shell px-inset pt-3 pb-2.5 tabular-nums"
  >
    {#each SPECIMEN_AXES as axis (axis)}
      {@const name = axis.toUpperCase()}
      {@const position = stage.position[axis]}
      {@const target = stage.target[axis]}
      {@const limits = stage.limits[axis]}
      {@const specimen = stage.specimen[axis]}
      {@const planned = coverage?.[axis] ?? []}
      {@const disabled = locked || position === undefined || !limits || limits[0] >= limits[1]}
      {@const text = draft?.axis === axis ? draft.text : undefined}
      {@const proposed = text ? Number(text) * unit.input.displayScale : undefined}
      <div
        class="group grid min-w-0 grid-cols-1 gap-1"
        onfocusout={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) draft = undefined;
        }}
      >
        <!-- The kit number fields also publish on blur and prefix drag. Neither should move a stage. -->
        <label
          class="flex h-ui-sm min-w-0 items-center gap-1.5 rounded-sm bg-element-bg px-2 ring-1 ring-control-line ring-inset group-focus-within:ring-focus has-user-invalid:ring-danger-fg has-disabled:opacity-50"
        >
          <span class="text-sm font-semibold" style:color="var(--axis-{axis})">
            {name}
          </span>
          <input
            bind:this={fields[axis]}
            type="number"
            inputmode="decimal"
            autocomplete="off"
            class="min-w-0 flex-1 bg-transparent text-right text-sm outline-none"
            aria-label="{name} position, {unit.label}"
            title="{name} position in {unit.label}. Press Enter to move the stage."
            value={text ?? (position === undefined ? '' : unit.format(position))}
            placeholder="–"
            required
            {disabled}
            min={limits && limits[0] / unit.input.displayScale}
            max={limits && limits[1] / unit.input.displayScale}
            step={unit.input.step / unit.input.displayScale}
            oninput={(event) =>
              (draft = {
                axis,
                text: event.currentTarget.value,
                unit
              })}
            onfocus={(event) => event.currentTarget.select()}
            onkeydown={(event) => keydown(event, axis)}
          />
          <span class="text-xs text-fg-muted">{unit.label}</span>
        </label>
        {#if ranges && limits && limits[1] > limits[0]}
          {@const preview = !disabled && text === undefined && hover?.axis === axis ? hover.value : undefined}
          {@const valid = proposed !== undefined && proposed >= limits[0] && proposed <= limits[1]}
          <div class="@container grid grid-cols-1 text-xs leading-4 text-fg-faint select-none">
            <div class="flex items-center justify-between gap-1">
              <span>{+unit.format(limits[0])}</span>
              {#if valid}
                <span class="truncate text-fg-muted">
                  Enter<span class="@max-[11rem]:hidden"> &nbsp;to move </span>
                </span>
              {:else if preview !== undefined}
                <span class="truncate text-fg-muted">
                  {+unit.format(preview)}<span class="@max-[11rem]:hidden">
                    &nbsp;{unit.label}
                  </span>
                </span>
              {:else if target !== undefined}
                <span class="truncate text-fg-muted">
                  <span class="@max-[11rem]:hidden"> Target&nbsp; </span>{+unit.format(target)}
                </span>
              {/if}
              <span>{+unit.format(limits[1])}</span>
            </div>
            <ContextMenu.Root>
              <ContextMenu.Trigger
                {disabled}
                class="relative flex h-3 items-center"
                oncontextmenu={(event) => {
                  menuAt = event.clientX || event.clientY ? atPointer(event, limits) : (proposed ?? position);
                }}
              >
                <span class="h-0.5 w-full rounded-full bg-line-selected"></span>
                {#if specimen}{@render band(specimen, limits, false)}{/if}
                {#each planned as span (span)}
                  {@render band(span, limits, true)}
                {/each}
                {#if target !== undefined}
                  <span
                    class="absolute size-2 -translate-x-1/2 rotate-45 border-2 border-stage-markers bg-shell"
                    style:left="{percent(target, limits)}%"
                  ></span>
                {/if}
                {#if position !== undefined}
                  <span
                    class="absolute h-full w-0.5 -translate-x-1/2 rounded-full bg-stage-markers"
                    style:left="{percent(position, limits)}%"
                  ></span>
                {/if}
                {@const pointer = valid ? proposed : preview}
                {#if pointer !== undefined}
                  <span
                    class={[
                      'absolute bottom-1/2 -translate-x-1/2 [clip-path:polygon(0_0,100%_0,50%_100%)]',
                      valid ? 'h-2 w-2.5 bg-fg' : 'h-1.5 w-2 bg-fg-muted'
                    ]}
                    style:left="{percent(pointer, limits)}%"
                  ></span>
                {/if}
                <span id="{id}-{axis}" class="sr-only">
                  {rangeLabel(name, limits, specimen, planned)}.
                  {#if position !== undefined}Position {unit.format(position)}
                    {unit.label}.{/if}
                  {#if target !== undefined}Target {unit.format(target)}
                    {unit.label}.{/if}
                  Enter to move, Escape to cancel.
                </span>
                <input
                  type="range"
                  aria-label="{name} proposed position, {unit.label}"
                  aria-describedby="{id}-{axis}"
                  aria-valuetext="{unit.format(valid ? proposed : (position ?? limits[0]))} {unit.label}"
                  class="absolute inset-x-0 -top-1 m-0 h-5 w-full cursor-ew-resize appearance-none opacity-0 disabled:cursor-not-allowed"
                  {disabled}
                  min={limits[0]}
                  max={limits[1]}
                  step={unit.input.step}
                  value={valid ? proposed : position}
                  onpointermove={(event) =>
                    (hover = {
                      axis,
                      value: atPointer(event, limits)
                    })}
                  onpointerleave={() => (hover = undefined)}
                  onpointerdown={(event) => {
                    if (event.pointerType === 'touch') menuAt = atPointer(event, limits);
                    if (event.button === 0)
                      event.currentTarget.focus({
                        preventScroll: true
                      });
                  }}
                  onpointercancel={() => (draft = undefined)}
                  oninput={(event) => propose(axis, event.currentTarget.valueAsNumber)}
                  onkeydown={(event) => keydown(event, axis)}
                />
              </ContextMenu.Trigger>
              <ContextMenu.Content
                onCloseAutoFocus={(event) => {
                  if (draft?.axis !== axis) return;
                  event.preventDefault();
                  fields[axis]?.focus({
                    preventScroll: true
                  });
                }}
              >
                {#if position !== undefined}
                  {@const value = menuAt ?? position}
                  <ContextMenu.Item {disabled} onSelect={() => propose(axis, value)}>
                    Go to {name}
                    {unit.format(value)}
                    {unit.label}…
                  </ContextMenu.Item>
                {/if}
              </ContextMenu.Content>
            </ContextMenu.Root>
          </div>
        {:else if ranges}
          <span class="h-7 text-center text-xs text-fg-faint"> Travel unavailable </span>
        {/if}
      </div>
    {/each}
  </section>
{/if}

<style>
  input[type='number'] {
    appearance: textfield;
  }

  input::-webkit-inner-spin-button,
  input::-webkit-outer-spin-button {
    appearance: none;
    margin: 0;
  }

  /* The travel markers and pointer coordinates use the entire track, right up to both limits. */
  input[type='range']::-webkit-slider-thumb {
    appearance: none;
    width: 0;
  }

  input[type='range']::-moz-range-thumb {
    border: 0;
    width: 0;
  }
</style>
