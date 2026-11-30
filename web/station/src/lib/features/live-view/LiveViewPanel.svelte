<script lang="ts">
  import { getLiveView } from '$lib/context.svelte';
  import { Prefs } from '$lib/core/prefs';
  import type { SpecimenAxis } from '$lib/core/types';
  import { SPATIAL_UNITS } from '$lib/features/run/StageNumericField.svelte';

  import ChannelDisplay from './ChannelDisplay.svelte';
  import { type LivePanel, LiveView, type PlaneBox } from './live-view.svelte';
  import Navigator from './Navigator.svelte';

  /** 1 plane, or 1 camera of it, with its marks. A drag pans, the wheel zooms at the pointer, a double-click fits. */
  let { panel }: { panel: LivePanel } = $props();
  const liveView = getLiveView();

  const WHEEL_SPEED = 0.0015;
  /** How far in a zoom goes: this many screen pixels for 1 camera pixel. */
  const MAX_MAGNIFY = 8;

  let canvas = $state<HTMLCanvasElement | null>(null);
  let width = $state(0);
  let height = $state(0);
  let pointer = $state<[number, number] | null>(null);
  let panning = $state(false);

  const view = $derived(liveView.view(panel.planeKey));
  const extent = $derived(LiveView.extent(panel.plane));
  const planeCameras = $derived(panel.planeKey.split(' '));
  // Only the first panel of a plane asks the cameras for a viewport; the others show the same box.
  const leads = $derived(panel.cameras[0] === planeCameras[0]);
  /** µm per screen pixel when the pictures fit. */
  const fitScale = $derived(width > 0 && height > 0 ? Math.max(extent.width / width, extent.height / height) : 1);
  const scale = $derived(fitScale / view.zoom);
  const shown: PlaneBox = $derived.by(() => {
    const [x, y] = view.center ?? [extent.left + extent.width / 2, extent.top + extent.height / 2];
    return {
      left: x - (width / 2) * scale,
      top: y - (height / 2) * scale,
      width: width * scale,
      height: height * scale
    };
  });
  const maxZoom = $derived.by(() => {
    void liveView.frames;
    const camera = panel.cameras[0];
    const header = liveView.renderer.header(camera, 'overview');
    const picture = panel.plane.pictures[camera];
    if (!header || !picture) return 64;
    const umPerPixel = Math.hypot(...picture.width) / header.sensor_width;
    return Math.max(1, fitScale / (umPerPixel / MAX_MAGNIFY));
  });

  $effect(() => {
    void liveView.frames;
    const draws = liveView.draws(panel.plane, panel.cameras);
    const box = shown;
    if (!canvas || width <= 0 || height <= 0) return;
    const ratio = window.devicePixelRatio || 1;
    const [w, h] = [Math.round(width * ratio), Math.round(height * ratio)];
    if (canvas.width !== w || canvas.height !== h) [canvas.width, canvas.height] = [w, h];
    void liveView.renderer.render(canvas, draws, { left: box.left, top: box.top, umPerPx: scale / ratio });
  });

  $effect(() => {
    if (!leads || width <= 0) return;
    liveView.requestViewport(panel.planeKey, planeCameras, view.zoomed ? shown : null);
  });

  /** The point of the plane under a place in the panel. */
  function planeAt(x: number, y: number): [number, number] {
    return [shown.left + x * scale, shown.top + y * scale];
  }

  function setCenter(x: number, y: number): void {
    const [left, top] = [extent.left, extent.top];
    view.center = [Math.min(left + extent.width, Math.max(left, x)), Math.min(top + extent.height, Math.max(top, y))];
  }

  function wheel(event: WheelEvent): void {
    event.preventDefault();
    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const [x, y] = [event.clientX - box.left, event.clientY - box.top];
    let delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1);
    delta = Math.max(-40, Math.min(40, delta));
    const zoom = Math.max(1, Math.min(maxZoom, view.zoom * Math.exp(-delta * WHEEL_SPEED)));
    if (zoom <= 1.0001) return view.fit();
    const [px, py] = planeAt(x, y);
    const next = fitScale / zoom;
    view.zoom = zoom;
    setCenter(px - (x - width / 2) * next, py - (y - height / 2) * next);
  }

  function press(event: PointerEvent): void {
    if (event.button !== 0 || !view.zoomed) return;
    const target = event.currentTarget as HTMLElement;
    target.setPointerCapture(event.pointerId);
    panning = true;
    let last = [event.clientX, event.clientY];
    const move = (moved: PointerEvent) => {
      const [cx, cy] = view.center ?? [extent.left + extent.width / 2, extent.top + extent.height / 2];
      setCenter(cx - (moved.clientX - last[0]) * scale, cy - (moved.clientY - last[1]) * scale);
      last = [moved.clientX, moved.clientY];
    };
    const end = () => {
      panning = false;
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', end);
      target.removeEventListener('pointercancel', end);
    };
    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', end);
    target.addEventListener('pointercancel', end);
  }

  // The scale bar: about a fifth of the panel, at 1, 2 or 5 times a power of 10.
  const bar = $derived.by(() => {
    const target = width * scale * 0.2;
    if (!(target > 0)) return null;
    const power = 10 ** Math.floor(Math.log10(target));
    const length = [5, 2, 1].map((step) => step * power).find((step) => step <= target) ?? power;
    return {
      px: length / scale,
      label: length >= 1000 ? `${+(length / 1000).toFixed(2)} mm` : `${+length.toFixed(1)} µm`
    };
  });

  // Where the pointer is on the specimen.
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const at = $derived.by(() => {
    const stage = liveView.stage;
    if (!pointer || !stage) return null;
    const [px, py] = planeAt(...pointer);
    const { right, down } = panel.plane;
    return (['x', 'y', 'z'] as const).map((axis) => ({
      axis,
      value: (stage[axis] + right[axis] * px + down[axis] * py) / unit.scale
    }));
  });

  // The axes mark: the axis that lies most along each screen direction, with its sign.
  const arms = $derived.by(() => {
    const along = (vector: Record<SpecimenAxis, number>) => {
      const axis = (['x', 'y', 'z'] as const).reduce((best, each) =>
        Math.abs(vector[each]) > Math.abs(vector[best]) ? each : best
      );
      return { axis, sign: Math.sign(vector[axis]) };
    };
    const right = along(panel.plane.right);
    const down = along(panel.plane.down);
    return { right, up: { axis: down.axis, sign: -down.sign } };
  });
</script>

<div
  class={['panel bg-image relative min-h-0 min-w-0 overflow-hidden', view.zoomed && 'zoomable', panning && 'panning']}
  bind:clientWidth={width}
  bind:clientHeight={height}
  role="img"
  aria-label="Live image of {panel.cameras.join(', ')}"
  onwheel={wheel}
  onpointerdown={press}
  onpointermove={(event) => {
    const box = event.currentTarget.getBoundingClientRect();
    pointer = [event.clientX - box.left, event.clientY - box.top];
  }}
  onpointerleave={() => (pointer = null)}
  ondblclick={() => view.fit()}
>
  <canvas bind:this={canvas} class="absolute inset-0 size-full"></canvas>

  <Navigator {panel} {view} {extent} {shown} />

  {#if Prefs.liveAxes.get()}
    <svg viewBox="0 0 48 48" class="mark axes" aria-hidden="true">
      <g stroke-width="2" stroke-linecap="round">
        <line x1="10" y1="38" x2="32" y2="38" style:stroke="var(--image-{arms.right.axis})" />
        <line x1="10" y1="38" x2="10" y2="16" style:stroke="var(--image-{arms.up.axis})" />
      </g>
      <circle cx="10" cy="38" r="2" fill="var(--on-image)" />
      <g class="font-mono text-sm font-medium" text-anchor="middle" dominant-baseline="central">
        <text x="41" y="38" style:fill="var(--image-{arms.right.axis})"
          >{arms.right.sign < 0 ? '−' : ''}{arms.right.axis.toUpperCase()}</text
        >
        <text x="10" y="7" style:fill="var(--image-{arms.up.axis})"
          >{arms.up.sign < 0 ? '−' : ''}{arms.up.axis.toUpperCase()}</text
        >
      </g>
    </svg>
  {/if}

  <div class="mark scale">
    {#if at}
      <span class="readout">
        {#each at as { axis, value } (axis)}
          <span><b>{axis.toUpperCase()}</b>{value.toFixed(unit.decimals)}</span>
        {/each}
      </span>
    {/if}
    {#if bar}
      <span>{bar.label}</span>
      <i class="bg-on-image block h-[3px] rounded-[1px]" style:width="{bar.px}px"></i>
    {/if}
  </div>

  <!-- A press or double-click on a card is for the card, not for the pan and the fit. -->
  <div
    class="cards"
    role="presentation"
    onpointerdown={(event) => event.stopPropagation()}
    ondblclick={(event) => event.stopPropagation()}
  >
    {#each panel.cameras as camera (camera)}
      <ChannelDisplay {camera} />
    {/each}
  </div>
</div>

<style>
  .panel {
    container: panel / size;
    --mark-inset: 1rem;
    --card-w: clamp(7rem, 22cqw, 11rem);
    --plot-h: clamp(10px, 7cqh, 28px);
    box-shadow: 0 0 0 1px var(--image-line);
    touch-action: none;
  }
  .panel.zoomable {
    cursor: grab;
  }
  .panel.panning {
    cursor: grabbing;
  }
  .mark {
    position: absolute;
    z-index: 2;
    pointer-events: none;
    filter: drop-shadow(0 1px 1px #000000e6) drop-shadow(0 0 2px #000000bf);
  }
  .axes {
    right: var(--mark-inset);
    top: var(--mark-inset);
    width: clamp(2rem, 10cqw, 3rem);
    height: clamp(2rem, 10cqw, 3rem);
    overflow: visible;
  }
  .scale {
    right: var(--mark-inset);
    bottom: var(--mark-inset);
    max-width: calc(50% - var(--mark-inset));
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 0.5rem;
    color: var(--on-image);
    font: 0.75rem var(--font-mono);
    font-variant-numeric: tabular-nums;
  }
  .readout {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.05rem 0.6rem;
    max-width: 100%;
    padding: 0.15rem 0.4rem;
    border-radius: 2px;
    background: var(--image-card);
    color: var(--on-image-muted);
    filter: none;
  }
  .readout span {
    white-space: nowrap;
  }
  .readout b {
    margin-right: 0.25rem;
    font-weight: 400;
    opacity: 0.7;
  }
  .cards {
    position: absolute;
    z-index: 3;
    left: var(--mark-inset);
    bottom: var(--mark-inset);
    display: flex;
    flex-wrap: wrap-reverse;
    gap: 0.4rem;
    max-width: calc(50% - var(--mark-inset));
  }
  .cards > :global(*) {
    width: var(--card-w);
  }
</style>
