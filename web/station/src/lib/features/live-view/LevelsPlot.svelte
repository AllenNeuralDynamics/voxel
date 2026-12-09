<script lang="ts">
  import { getLiveView } from '$lib/context.svelte';
  import { AreaCamera } from '$lib/core/device.svelte';
  import { displayName } from '@voxel/kit/format';

  /**
   * 1 camera's histogram over its range, with grips for the black and white levels and the levels as typed numbers at
   * its ends. The wheel zooms the range; a double-click sets auto levels. `--plot-h` sets the plot's height.
   */
  let { camera }: { camera: string } = $props();
  const liveView = getLiveView();

  const POINTS = 64;
  const WHEEL_SPEED = 0.002;
  /** The narrowest range the wheel zooms to, as a share of the camera's range. */
  const MIN_RANGE = 0.01;
  const uid = $props.id();
  const found = $derived(liveView.cameras.get(camera));
  const name = $derived(displayName(liveView.channel(camera)));
  const color = $derived(liveView.color(camera));
  const streaming = $derived(liveView.session?.device(camera, AreaCamera)?.streamInfo !== undefined);
  const levels = $derived(liveView.levels(camera));
  const range = $derived(liveView.window(camera));
  const at = (value: number) => Math.max(0, Math.min(100, ((value - range[0]) / (range[1] - range[0])) * 100));
  const black = $derived(at(levels[0]));
  const white = $derived(at(levels[1]));

  // The bins inside the range, summed into POINTS steps; the square root keeps the faint tail of the data in sight.
  const area = $derived.by(() => {
    const bins = found?.histogram;
    if (!bins || !found) return '';
    const perBin = (found.maxValue + 1) / bins.length;
    const steps = Array.from({ length: POINTS }, (_, step) => {
      const from = range[0] + ((range[1] - range[0]) * step) / POINTS;
      const to = range[0] + ((range[1] - range[0]) * (step + 1)) / POINTS;
      let sum = 0;
      for (let index = Math.floor(from / perBin); index < Math.min(bins.length, Math.ceil(to / perBin)); index++)
        sum += bins[index];
      return Math.sqrt(sum);
    });
    const top = Math.max(...steps, 1);
    const line = steps.map(
      (value, step) => `L${((step + 0.5) * (128 / POINTS)).toFixed(2)} ${(40 - (value / top) * 38).toFixed(2)}`
    );
    return `M0 40${line.join('')}L128 40Z`;
  });

  let plot = $state<HTMLElement | null>(null);
  // While a number is typed, the levels that follow the image do not overwrite it.
  let editing = $state<'black' | 'white' | null>(null);
  let draft = $state('');
  let dragging = $state<'black' | 'white' | null>(null);

  function drag(which: 'black' | 'white', event: PointerEvent): void {
    if (event.button !== 0 || !plot) return;
    event.preventDefault();
    const grip = event.currentTarget as HTMLElement;
    grip.setPointerCapture(event.pointerId);
    dragging = which;
    const move = (moved: PointerEvent) => {
      const box = plot!.getBoundingClientRect();
      const value = range[0] + ((moved.clientX - box.left) / box.width) * (range[1] - range[0]);
      const [low, high] = liveView.levels(camera);
      const kept = Math.max(range[0], Math.min(range[1], value));
      liveView.setLevels(camera, which === 'black' ? [Math.min(kept, high - 1), high] : [low, Math.max(kept, low + 1)]);
    };
    const end = () => {
      dragging = null;
      grip.removeEventListener('pointermove', move);
      grip.removeEventListener('pointerup', end);
      grip.removeEventListener('pointercancel', end);
    };
    grip.addEventListener('pointermove', move);
    grip.addEventListener('pointerup', end);
    grip.addEventListener('pointercancel', end);
  }

  /** Zooms the range around the value under the pointer. */
  function zoom(event: WheelEvent): void {
    event.preventDefault();
    event.stopPropagation();
    if (!plot) return;
    const max = found?.maxValue ?? 65535;
    const box = plot.getBoundingClientRect();
    const share = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width));
    const delta = Math.max(-40, Math.min(40, event.deltaY * (event.deltaMode === 1 ? 16 : 1)));
    const [low, high] = range;
    const width = Math.min(max, Math.max(max * MIN_RANGE, (high - low) * Math.exp(delta * WHEEL_SPEED)));
    const from = Math.max(0, Math.min(max - width, low + (high - low) * share - width * share));
    liveView.setWindow(camera, [Math.round(from), Math.round(from + width)]);
  }

  function type(which: 'black' | 'white'): void {
    editing = null;
    const value = Number(draft.trim());
    if (draft.trim() === '' || !Number.isFinite(value)) return;
    liveView.setLevels(camera, which === 'black' ? [value, levels[1]] : [levels[0], value]);
  }
</script>

<div class={['levels-plot', !liveView.inPreview(camera) && 'off']}>
  <div
    class="plot relative mb-2"
    bind:this={plot}
    role="presentation"
    onwheel={zoom}
    ondblclick={() => liveView.setLevels(camera, undefined)}
  >
    <svg viewBox="0 0 128 40" preserveAspectRatio="none" aria-hidden="true" class="block w-full">
      <defs>
        <clipPath id="{uid}-in">
          <rect y="0" height="40" x={black * 1.28} width={(white - black) * 1.28} />
        </clipPath>
      </defs>
      <path d={area} fill="#ffffff2e" />
      <path d={area} fill={color} fill-opacity={streaming ? 0.6 : 0.2} clip-path="url(#{uid}-in)" />
    </svg>
    {#each [['black', black], ['white', white]] as const as [which, left] (which)}
      <span
        class={['level', which, dragging === which && 'drag']}
        style:left="{left}%"
        title={which === 'black' ? 'Black level' : 'White level'}
        role="slider"
        tabindex="-1"
        aria-label="{name} {which} level"
        aria-valuenow={levels[which === 'black' ? 0 : 1]}
        onpointerdown={(event) => drag(which, event)}
      >
        <svg viewBox="0 0 8 10" aria-hidden="true"><path d="M4 .6 7.4 3.6V9.4H.6V3.6Z" /></svg>
      </span>
    {/each}
  </div>
  <div class="numbers grid grid-cols-2 items-center gap-1">
    {#each ['black', 'white'] as const as which (which)}
      <input
        class={['number', which === 'white' && 'justify-self-end text-right']}
        value={editing === which ? draft : String(levels[which === 'black' ? 0 : 1])}
        inputmode="numeric"
        autocomplete="off"
        aria-label="{name} {which} level"
        onfocus={(event) => {
          draft = event.currentTarget.value;
          editing = which;
        }}
        oninput={(event) => (draft = event.currentTarget.value)}
        onblur={() => type(which)}
        onkeydown={(event) => event.key === 'Enter' && event.currentTarget.blur()}
      />
    {/each}
  </div>
</div>

<style>
  /* A channel the preview leaves out stays, faint, so its levels can be set before it is turned on. */
  .off .plot > svg {
    opacity: 0.22;
  }
  .plot,
  .plot > svg {
    height: var(--plot-h, 28px);
  }
  .level {
    position: absolute;
    top: 0;
    bottom: -8px;
    width: 11px;
    margin-left: -5.5px;
    cursor: ew-resize;
    touch-action: none;
  }
  .level::before {
    content: '';
    position: absolute;
    left: 5px;
    top: 0;
    width: 1px;
    height: var(--plot-h, 28px);
    background: #ffffff59;
  }
  .level svg {
    position: absolute;
    left: 2.5px;
    top: var(--plot-h, 28px);
    width: 6px;
    height: 7.5px;
    overflow: visible;
  }
  .level.black path {
    fill: none;
    stroke: #f2f2f2a6;
    stroke-width: 1.5;
    stroke-linejoin: round;
  }
  .level.white path {
    fill: #f2f2f2a6;
  }
  .level:hover::before,
  .level.drag::before {
    background: #f2f2f2b3;
  }
  .level.black:hover path,
  .level.black.drag path {
    stroke: var(--on-image);
  }
  .level.white:hover path,
  .level.white.drag path {
    fill: var(--on-image);
  }
  .number {
    width: calc(5ch + 6px);
    min-width: 0;
    padding: 0 2px;
    border-radius: 2px;
    background: none;
    color: var(--on-image-muted);
    font: 0.75rem/1.2 var(--font-mono);
    font-variant-numeric: tabular-nums;
    outline: none;
  }
  .number:hover {
    color: #f2f2f2c7;
  }
  .number:focus {
    color: var(--on-image);
  }
  .number:focus-visible {
    outline: 2px solid var(--focus);
    outline-offset: 1px;
  }
  /* In a small panel the card shows its name only. */
  @container panel (max-height: 14rem) or (max-width: 16rem) {
    .plot,
    .numbers {
      display: none;
    }
  }
</style>
