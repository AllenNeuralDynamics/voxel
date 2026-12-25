<script lang="ts">
  import { followThresholds, thresholdRange } from '$lib/models/instrument/plan';
  import { Prefs } from '$lib/ui/prefs';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { deviceName, projectDividers, zoneSlices, type Divider, type Guide } from '$lib/ui/spatial/zone-dividers';
  import { NumberInput } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { Scene } from '@voxel/viewer';

  import { choice, toggle } from './LayerSettings.svelte';
  import { usePlan } from './plan.svelte';

  let { avoid }: { avoid: Scene.LabelBounds[] } = $props();

  const viewer = Scene.useViewer();
  const layer = viewer.view.layer('zones');
  const plan = usePlan();
  const { session, task, taskId } = $derived(plan);
  const labelModes = ['Full', 'Names', 'On hover'] as const;
  const zoneLabels = layer.pref<(typeof labelModes)[number]>('labels', 'Full', (v) =>
    labelModes.some((mode) => mode === v)
  );
  const margins = layer.pref('margins', true);
  const editZones = layer.pref('editable', true);
  const editable = $derived(editZones.get() && !plan.readOnly);

  const thresholds = $derived(
    !session || (taskId && !task)
      ? []
      : followThresholds(session.instrument.state.get('positions') ?? {}, task?.positions).map((point) => ({
          ...point,
          id: point.device + ':' + point.index
        }))
  );
  const taskNumber = $derived(String(plan.taskIndex + 1).padStart(2, '0'));
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const slices = $derived(session ? zoneSlices(thresholds, session.stage.specimen) : []);
  let surface: HTMLDivElement;
  let draft = $state.raw<{ origin: Guide; at: number }>();
  let saving = $state(false);
  let cancel: (() => void) | undefined;

  const guides = $derived.by(() => {
    if (!layer.visible || !viewer.plane) return [];
    const points = thresholds.map((point) => (point === draft?.origin.divider ? { ...point, at: draft.at } : point));
    return projectDividers(viewer, points, avoid, draft?.origin);
  });

  export function obstacles() {
    return guides.flatMap(({ grip }) => (grip ? [grip.bounds] : []));
  }

  function limits({ rule, index }: Divider) {
    return thresholdRange(rule, index, session?.stage.limits[rule.axis]);
  }

  function withThreshold({ rule, index }: Divider, value: number) {
    return { ...rule, at: rule.at.with(index, value) };
  }

  function save(origin: Guide, value: number) {
    const point = origin.divider;
    if (!plan.editor || !editable || saving || !thresholds.includes(point) || value === point.at) return;
    const { session, preview } = plan.editor;
    const { device, overridden } = point;
    const next = withThreshold(point, value);
    const request = overridden
      ? task && session.setTaskPosition(task, device, next)
      : session.setPositionRule(device, next);
    if (!request) return;
    saving = true;
    draft = { origin, at: value };
    return preview.commit(request).finally(() => {
      draft = undefined;
      saving = false;
    });
  }

  // A different task, instrument, camera or rule invalidates the reference for a drag.
  $effect(() => {
    void thresholds;
    void session;
    void editable;
    void layer.visible;
    void viewer.width;
    void viewer.height;
    void viewer.pose;
    return () => cancel?.();
  });

  function drag(event: PointerEvent, guide: Guide) {
    if (!plan.editor || !editable || saving || cancel) return;
    if (!event.isPrimary || event.button !== 0 || event.ctrlKey || event.metaKey) return;
    const { session, preview } = plan.editor;
    const { divider, nx, ny } = guide;
    const [low, high] = limits(divider);
    if (low > high) return;
    const { clientX, clientY, pointerId } = event;
    const { scale } = viewer.pose;
    const controller = new AbortController();
    const { signal } = controller;
    let release: (() => void) | undefined;
    event.preventDefault();
    (event.currentTarget as HTMLButtonElement).focus({ preventScroll: true });
    // Moving through another threshold can temporarily remove a grip from the DOM.
    const capture = surface;
    capture.setPointerCapture(pointerId);

    function finish(commit = false) {
      controller.abort();
      cancel = undefined;
      if (capture.hasPointerCapture(pointerId)) capture.releasePointerCapture(pointerId);
      const at = draft?.at;
      draft = undefined;
      if (commit && at !== undefined && at !== divider.at) reportFailure(save(guide, at));
      else preview.clear();
      release?.();
    }
    function update(e: PointerEvent) {
      if (e.pointerId !== pointerId) return;
      const delta = nx * (e.clientX - clientX) + ny * (e.clientY - clientY);
      if (release || Math.abs(delta) >= 2) {
        release ??= session.edits.hold();
        const at = Math.max(low, Math.min(high, Math.round(divider.at + delta / scale)));
        if (at !== draft?.at) {
          draft = { origin: guide, at };
          if (at === divider.at) preview.clear();
          else if (e.type !== 'pointerup') {
            preview.update({
              task_id: divider.overridden ? task?.id : undefined,
              positions: { [divider.device]: withThreshold(divider, at) }
            });
          }
        }
      }
      if (e.type === 'pointerup') finish(true);
    }
    cancel = () => finish();
    capture.addEventListener('pointermove', update, { signal });
    capture.addEventListener('pointerup', update, { signal });
    capture.addEventListener('lostpointercapture', cancel, { signal });
    capture.addEventListener('pointercancel', cancel, { signal });
    window.addEventListener('blur', cancel, { signal });
    window.addEventListener(
      'keydown',
      (e) => {
        if (e.key !== 'Escape') return;
        e.preventDefault();
        e.stopPropagation();
        finish();
      },
      { signal, capture: true }
    );
  }

  function nudge(event: KeyboardEvent, guide: Guide) {
    if (!editable || saving || cancel || event.metaKey || event.ctrlKey) return;
    const { divider, nx, ny } = guide;
    const dx = Number(event.key === 'ArrowRight') - Number(event.key === 'ArrowLeft');
    const dy = Number(event.key === 'ArrowDown') - Number(event.key === 'ArrowUp');
    const direction = Math.round(nx * dx + ny * dy);
    if (!direction) return;
    event.preventDefault();
    const [low, high] = limits(divider);
    const at = divider.at + direction * (event.shiftKey ? 100 : 10);
    if (low <= high) reportFailure(save(guide, Math.max(low, Math.min(high, at))));
  }
</script>

{#if thresholds.length}
  <Scene.Layer id="zones" label="Zone dividers" count={thresholds.length}>
    <Scene.Rectangles
      data={slices}
      visible={!viewer.plane}
      placement="background"
      interactive={false}
      fill={{ opacity: 0.075 }}
      stroke={{ opacity: 0.35 }}
    />
    {@render dividers()}
    {#snippet settings(_fallback, portal)}
      {@render choice('Labels', labelModes, zoneLabels, portal)}
      {@render toggle('Margins', margins)}
      {@render toggle('Edit dividers', editZones)}
    {/snippet}
  </Scene.Layer>
{/if}

{#snippet dividers()}
  <div class="guides text-sm leading-[1.4] tabular-nums" bind:this={surface}>
    {#each guides as guide (guide.divider.id)}
      {@const { divider, grip } = guide}
      {@const { device, rule, index, overridden } = divider}
      {@const name = deviceName(device)}
      {@const transition = rule.order[index] + ' → ' + rule.order[index + 1]}
      {@const scope = overridden ? 'Task ' + taskNumber + ' / ' + task?.id : 'Instrument'}
      {@const description = scope + ' / ' + name + ' / ' + rule.axis.toUpperCase() + ' / ' + transition}
      {@const [low, high] = limits(divider)}
      {@const locked = !editable || low > high}
      <div
        class="guide"
        class:engaged={draft?.origin.divider.id === divider.id}
        style:--axis={'var(--image-' + rule.axis + ', var(--axis-' + rule.axis + '))'}
      >
        <div
          class="line"
          aria-hidden="true"
          style:left={guide.x + 'px'}
          style:top={guide.y + 'px'}
          style:rotate={guide.angle + 'rad'}
          style:height={(margins.get() ? guide.band : 0) + 'px'}
        ></div>
        {#if grip}
          <div
            class="handle"
            class:before={grip.before}
            class:compact={grip.compact || zoneLabels.get() === 'On hover'}
            class:full={!grip.compact && zoneLabels.get() === 'Full'}
            class:stacked={guide.stacked}
            style:left={grip.left + 'px'}
            style:top={grip.top + 'px'}
          >
            <button
              type="button"
              title={description}
              aria-label={(overridden ? taskNumber : 'I') +
                ' ' +
                description +
                ', ' +
                unit.format(divider.at) +
                ' ' +
                unit.label}
              aria-disabled={locked}
              style:cursor={locked ? 'default' : Math.abs(guide.nx) >= Math.abs(guide.ny) ? 'ew-resize' : 'ns-resize'}
              onpointerdown={(event) => drag(event, guide)}
              onkeydown={(event) => nudge(event, guide)}
            >
              <span class="badge" class:override={overridden}>{overridden ? taskNumber : 'I'}</span>
              <span class="name truncate">{name}{rule.at.length > 1 ? ' / ' + transition : ''}</span>
            </button>
            <label class="coordinate" title={description} style:--digits={unit.format(divider.at).length + 'ch'}>
              {#key rule.axis + ':' + scope}
                <NumberInput
                  aria-label={'Threshold for ' + description}
                  value={divider.at}
                  min={Number.isFinite(low) ? low : null}
                  max={Number.isFinite(high) ? high : null}
                  disabled={locked}
                  {...unit.input}
                  onEditStart={plan.holdEdit}
                  onChange={(value) => save(guide, value)}
                />
              {/key}
              {unit.label}
            </label>
          </div>
        {/if}
      </div>
    {/each}
  </div>
{/snippet}

<style>
  .guides {
    position: absolute;
    inset: 0;
    pointer-events: none;
    touch-action: none;
    isolation: isolate;
  }
  .line {
    position: absolute;
    width: 150cqmax;
    translate: -50% -50%;
    color: var(--on-image);
  }
  .line::before,
  .line::after {
    content: '';
    position: absolute;
    inset: 0;
    background: currentColor;
    opacity: 0.065;
  }
  .line::after {
    top: 50%;
    height: 1px;
    opacity: 0.35;
  }
  .handle {
    position: absolute;
    translate: -50% -50%;
    width: max-content;
    pointer-events: auto;
    touch-action: none;
    color: var(--fg);
    z-index: 1;
  }
  button {
    position: relative;
    display: flex;
    border-radius: var(--radius-xs);
    touch-action: none;
    white-space: nowrap;
  }
  button::before {
    content: '';
    position: absolute;
    inset: -4px calc(-1 * var(--spacing));
  }
  .badge,
  .name,
  .coordinate {
    height: 1lh;
    padding-inline: var(--spacing);
    background: var(--floating);
    border-radius: var(--radius-xs);
  }
  .badge {
    box-shadow: inset 0 0 0 1px var(--line);
    background: var(--raised);
    color: var(--fg-muted);
    text-align: center;
  }
  .badge.override {
    color: var(--pane);
    background: var(--fg);
    box-shadow: none;
  }
  .stacked .badge {
    outline: 1px solid var(--line);
    filter: drop-shadow(-3px 3px var(--line));
  }
  /* Only the badge sizes the centered grip. The caption can open on either side. */
  .name,
  .coordinate {
    position: absolute;
    left: calc(100% + var(--spacing));
    width: min(11.25rem, 40cqw);
    text-align: left;
  }
  .name {
    top: 0;
  }
  .coordinate {
    top: 100%;
    display: flex;
    gap: 4px;
    align-items: center;
    font-family: var(--font-mono);
    color: var(--fg-muted);
    cursor: text;
    border-top-left-radius: 0;
    border-top-right-radius: 0;
  }
  .coordinate :global(input) {
    max-width: calc(100% - 3ch);
  }
  .coordinate:not(:focus-within) :global(input) {
    max-width: min(var(--digits), calc(100% - 3ch));
  }
  .coordinate:focus-within {
    outline: 1px solid var(--focus);
    color: var(--fg);
  }
  .before .name,
  .before .coordinate {
    left: auto;
    right: calc(100% + var(--spacing));
  }
  .guide:not(.engaged) .handle:not(:hover, :focus-within):not(.full) .coordinate,
  .guide:not(.engaged) .compact:not(:hover, :focus-within) .name {
    display: none;
  }
  .guide:is(.engaged, :hover, :focus-within) .line {
    color: var(--axis);
  }
  .guide:is(.engaged, :hover, :focus-within) .line::before {
    opacity: 0.16;
  }
  .guide:is(.engaged, :hover, :focus-within) .line::after {
    opacity: 1;
    background: currentColor;
  }
  .guide:is(.engaged, :hover, :focus-within) .badge {
    outline: 1px solid var(--axis);
  }
  .guide:is(.engaged, :hover, :focus-within) .handle {
    z-index: 2;
  }
</style>
