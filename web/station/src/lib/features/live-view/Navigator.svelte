<script lang="ts">
  import { getLiveView } from '$lib/context.svelte';

  import type { LivePanel, PlaneBox, PlaneView } from './live-view.svelte';

  /** The whole plane, small, with the part the panel shows. While zoomed in, a press centers the view there and a
   * drag moves it. */
  interface Props {
    panel: LivePanel;
    view: PlaneView;
    /** Every picture of the plane. */
    extent: PlaneBox;
    /** What the panel shows. */
    shown: PlaneBox;
  }

  let { panel, view, extent, shown }: Props = $props();
  const liveView = getLiveView();

  let canvas = $state<HTMLCanvasElement | null>(null);
  let width = $state(0);
  let height = $state(0);
  let dragging = $state(false);

  // In % of the navigator. The navigator cuts off what lies past its edges.
  const frame = $derived({
    x: ((shown.left + shown.width / 2 - extent.left) / extent.width) * 100,
    y: ((shown.top + shown.height / 2 - extent.top) / extent.height) * 100,
    width: (shown.width / extent.width) * 100,
    height: (shown.height / extent.height) * 100
  });

  $effect(() => {
    void liveView.frames;
    const draws = liveView.draws(panel.plane, panel.cameras);
    if (!canvas || width <= 0 || height <= 0) return;
    const ratio = window.devicePixelRatio || 1;
    const [w, h] = [Math.round(width * ratio), Math.round(height * ratio)];
    if (canvas.width !== w || canvas.height !== h) [canvas.width, canvas.height] = [w, h];
    const umPerPx = Math.max(extent.width / canvas.width, extent.height / canvas.height);
    void liveView.renderer.render(canvas, draws, { left: extent.left, top: extent.top, umPerPx });
  });

  function centerAt(event: PointerEvent, box: DOMRect): void {
    const x = extent.left + ((event.clientX - box.left) / box.width) * extent.width;
    const y = extent.top + ((event.clientY - box.top) / box.height) * extent.height;
    view.moveTo([x, y], extent);
  }

  function press(event: PointerEvent): void {
    if (!view.zoomed || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const target = event.currentTarget as HTMLElement;
    const box = target.getBoundingClientRect();
    target.setPointerCapture(event.pointerId);
    dragging = true;
    centerAt(event, box);
    const move = (moved: PointerEvent) => centerAt(moved, box);
    const end = () => {
      dragging = false;
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', end);
      target.removeEventListener('pointercancel', end);
    };
    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', end);
    target.addEventListener('pointercancel', end);
  }
</script>

<div
  class={['navigator', view.zoomed && 'zoomed', dragging && 'drag']}
  style:aspect-ratio="{extent.width} / {extent.height}"
  bind:clientWidth={width}
  bind:clientHeight={height}
  onpointerdown={press}
  role="presentation"
>
  <canvas bind:this={canvas} class="block size-full"></canvas>
  <!-- At least 16px each way, so a deep zoom still shows a box, around the true middle. -->
  <i
    class="absolute -translate-1/2"
    style:left="{frame.x}%"
    style:top="{frame.y}%"
    style:width="max(16px, {frame.width}%)"
    style:height="max(16px, {frame.height}%)"
  ></i>
</div>

<style>
  .navigator {
    position: absolute;
    z-index: 2;
    left: var(--mark-inset);
    top: var(--mark-inset);
    width: clamp(2.5rem, 15cqw, 7.5rem);
    overflow: hidden;
    pointer-events: none;
    box-shadow: 0 0 0 1px var(--image-line);
    background: var(--image-bg);
  }
  .navigator i {
    display: none;
    box-shadow: inset 0 0 0 1px var(--on-image-muted);
  }
  .navigator.zoomed {
    pointer-events: auto;
    cursor: grab;
  }
  .navigator.zoomed i {
    display: block;
  }
  .navigator.zoomed:hover i,
  .navigator.drag i {
    box-shadow: inset 0 0 0 1px var(--on-image);
  }
  .navigator.drag {
    cursor: grabbing;
  }
</style>
