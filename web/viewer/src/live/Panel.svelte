<script lang="ts">
  import { onMount, type Snippet } from 'svelte';
  import { devicePixelRatio } from 'svelte/reactivity/window';

  import { ContextMenu } from '@voxel/kit';

  import { canvasFocus } from '../controls/canvas-focus';
  import CanvasMenu from '../controls/CanvasMenu.svelte';
  import { specimenPosition, type PlanePoint, type XYZ } from '../geometry/plane';
  import { liveCanvas } from './canvas.svelte';
  import { getViewer, providePanel, type PanelContext } from './context';
  import { magnification, project, rulerLabel, toolKeys } from './inspection';
  import type { Renderer } from './renderer';
  import { menuTarget, pictureAtStage, type MenuTarget } from './source';

  let {
    renderer,
    cameras,
    menu,
    children
  }: {
    renderer: Renderer;
    cameras: string[];
    menu?: Snippet<[target: MenuTarget]>;
    children?: Snippet<[panel: PanelContext]>;
  } = $props();

  const viewer = getViewer();
  const plane = $derived(viewer.plane);
  const source = $derived(plane.source);
  const stage = $derived(source.stage);
  const label = $derived('Live image of ' + cameras.join(', '));
  const images = $derived(cameras.map((id) => source.images.get(id)).filter((image) => image.available));
  const draws = $derived(
    images.map((image) => ({
      id: image.id,
      picture: pictureAtStage(source, plane.geometry, image.id),
      levels: image.levels,
      stops: image.stops
    }))
  );
  let canvas: HTMLCanvasElement;
  let width = $state(0);
  let height = $state(0);
  let pointer = $state.raw<[number, number] | null>(null);
  let target = $state.raw<MenuTarget>();
  let drag = $state.raw<{ id: number; x: number; y: number; start?: PlanePoint }>();
  const frame = $derived(plane.viewport(width, height));
  const cursor = $derived(pointer && planeAt(...pointer));
  // In an overlay use the first available camera as the sensor-pixel reference.
  const ratio = $derived.by(() => {
    const image = images[0];
    const sample = image?.overview ?? image?.detail;
    if (!sample) return undefined;
    const pixels = sample.sensorWidth ?? sample.width / sample.region.width;
    return magnification(plane.geometry.pictures[image.id].width, pixels, frame.scale, devicePixelRatio.current ?? 1);
  });
  const maximum = $derived(ratio ? Math.max(1, (8 * plane.zoom) / ratio) : 64);
  const minimum = $derived(ratio ? Math.min(1, plane.zoom / ratio) : 1);
  const measuring = $derived(plane.tool === 'measure');
  const ruler = $derived(measuring && images.length ? plane.ruler : undefined);

  const panel = providePanel({
    activate: () => {
      viewer.active = panel;
    },
    get magnification() {
      return ratio;
    },
    zoomBy: (factor) => plane.zoomAt(plane.center, factor, maximum, minimum),
    get images() {
      return images;
    },
    get canZoomIn() {
      return plane.zoom < maximum;
    },
    zoomIn: (point) => plane.zoomAt(point, 1.25, maximum, minimum),
    get viewport() {
      return frame;
    },
    get width() {
      return width;
    },
    get height() {
      return height;
    },
    get cursor() {
      return cursor;
    },
    get position() {
      return stage && cursor ? specimenPosition(plane.geometry, cursor, stage) : null;
    },
    get draws() {
      return draws;
    },
    focus: () => canvas.focus({ preventScroll: true })
  });
  onMount(() => {
    viewer.panels.add(panel);
    return () => {
      if (viewer.active === panel) viewer.active = undefined;
      viewer.panels.delete(panel);
    };
  });

  function planeAt(x: number, y: number): PlanePoint {
    return [frame.box.left + x * frame.scale, frame.box.top + y * frame.scale];
  }

  // Only the image handles camera gestures. Overlays can use wheel, double-click and pointer capture independently.
  function gestures(node: HTMLCanvasElement) {
    function capture(event: MouseEvent) {
      panel.activate();
      if (!menu) return;
      // Keyboard context clicks have no pointer position. Use the center of this panel.
      const point =
        event.clientX || event.clientY ? planeAt(event.offsetX, event.offsetY) : planeAt(width / 2, height / 2);
      target = menuTarget(source, plane.geometry, cameras, point);
    }
    function wheel(event: WheelEvent) {
      event.preventDefault();
      panel.activate();
      const dy = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? height : 1);
      plane.zoomAt(
        planeAt(event.offsetX, event.offsetY),
        Math.exp(-Math.max(-40, Math.min(40, dy)) * 0.0015),
        maximum,
        minimum
      );
    }
    function start(event: PointerEvent) {
      panel.activate();
      if (event.pointerType !== 'mouse') capture(event);
      if (event.button !== 0 || drag) return;
      focusFromPointer();
      const measure = measuring && !event.shiftKey;
      if (measure ? !images.length : !plane.zoomed) return;
      node.setPointerCapture(event.pointerId);
      if (measure) plane.ruler = undefined;
      drag = {
        id: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        start: measure ? planeAt(event.offsetX, event.offsetY) : undefined
      };
    }
    function move(event: PointerEvent) {
      pointer = [event.offsetX, event.offsetY];
      if (drag?.id !== event.pointerId) return;
      if (drag.start) {
        if (measuring) plane.ruler = [drag.start, planeAt(event.offsetX, event.offsetY)];
        return;
      }
      const [x, y] = plane.center;
      plane.moveTo([x + (drag.x - event.clientX) * frame.scale, y + (drag.y - event.clientY) * frame.scale]);
      drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
    }
    function key(event: KeyboardEvent) {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const [x, y] = plane.center;
      const step = frame.scale * (event.shiftKey ? 100 : 20);
      switch (event.key) {
        case 'Escape':
          if (!measuring) return;
          drag = undefined;
          if (plane.ruler) plane.ruler = undefined;
          else plane.tool = 'pan';
          break;
        case 'Home':
        case 'h':
          plane.fit();
          break;
        case '=':
        case '+':
          panel.zoomIn([x, y]);
          break;
        case '-':
          panel.zoomBy(0.8);
          break;
        case 'ArrowLeft':
          plane.moveTo([x - step, y]);
          break;
        case 'ArrowRight':
          plane.moveTo([x + step, y]);
          break;
        case 'ArrowUp':
          plane.moveTo([x, y - step]);
          break;
        case 'ArrowDown':
          plane.moveTo([x, y + step]);
          break;
        default:
          return;
      }
      event.preventDefault();
      event.stopPropagation();
    }
    const controller = new AbortController();
    const { signal } = controller;
    const focusFromPointer = canvasFocus(node, signal);
    node.addEventListener('focus', panel.activate, { signal });
    node.addEventListener('wheel', wheel, { passive: false, signal });
    node.addEventListener('contextmenu', capture, { signal });
    node.addEventListener('pointerdown', start, { signal });
    node.addEventListener('pointermove', move, { signal });
    node.addEventListener(
      'pointerup',
      (event) => {
        if (drag?.start && drag.id === event.pointerId && measuring) {
          plane.ruler =
            event.clientX === drag.x && event.clientY === drag.y
              ? undefined
              : [drag.start, planeAt(event.offsetX, event.offsetY)];
        }
      },
      { signal }
    );
    node.addEventListener('lostpointercapture', () => (drag = undefined), { signal });
    node.addEventListener('pointerleave', () => (pointer = null), { signal });
    node.addEventListener(
      'dblclick',
      () => {
        if (!measuring) plane.fit();
      },
      { signal }
    );
    node.addEventListener('keydown', key, { signal });
    return () => controller.abort();
  }
</script>

{#snippet surface()}
  <canvas
    bind:this={canvas}
    {@attach gestures}
    {@attach liveCanvas(renderer, () => ({ draws, width, height, ...frame }))}
    class="absolute inset-0 size-full touch-none outline-none"
    class:zoomed={plane.zoomed}
    class:measuring
    class:panning={!!drag && !drag.start}
    tabindex="0"
    aria-label={label}
    aria-keyshortcuts="{toolKeys.pan} {toolKeys.measure} Home H + - ArrowLeft ArrowRight ArrowUp ArrowDown Escape"
  ></canvas>
{/snippet}

<div class="live relative min-h-0 min-w-0 overflow-hidden bg-image" bind:clientWidth={width} bind:clientHeight={height}>
  {#if menu}
    <ContextMenu.Root>
      <ContextMenu.Trigger class="absolute inset-0">{@render surface()}</ContextMenu.Trigger>
      <CanvasMenu>
        {#if target}{@render menu(target)}{/if}
      </CanvasMenu>
    </ContextMenu.Root>
  {:else}
    {@render surface()}
  {/if}
  {#if plane.layout === 'split' && plane.cameras.length > 1}
    <div class="channel-label">{source.images.get(cameras[0]).label}</div>
  {/if}
  {#if ruler}
    {@const [x1, y1] = project(ruler[0], frame.box, frame.scale)}
    {@const [x2, y2] = project(ruler[1], frame.box, frame.scale)}
    {@const midX = (x1 + x2) / 2}
    {@const midY = (y1 + y2) / 2}
    <svg class="pointer-events-none absolute inset-0 size-full text-warning" aria-hidden="true">
      <line {x1} {x2} {y1} {y2} stroke="var(--image-bg)" stroke-width="3" />
      <line {x1} {x2} {y1} {y2} stroke="currentColor" stroke-width="1.5" />
      <circle cx={x1} cy={y1} r="3.5" fill="currentColor" stroke="var(--image-bg)" />
      <circle cx={x2} cy={y2} r="3.5" fill="currentColor" stroke="var(--image-bg)" />
    </svg>
    {#if midX >= 0 && midX <= width && midY >= 0 && midY <= height}
      <span
        class="pointer-events-none absolute -translate-x-1/2 rounded-sm bg-image px-1.5 py-0.5 text-sm whitespace-nowrap text-on-image tabular-nums"
        style:left="clamp(3rem, {midX}px, 100% - 3rem)"
        style:top="clamp(0.25rem, {midY}px - 2rem, 100% - 2rem)"
      >
        {rulerLabel(ruler, plane.calibrated)}
      </span>
    {/if}
  {/if}
  {@render children?.(panel)}
</div>

<style>
  .live {
    container: panel / size;
    --live-action: calc(var(--ui-md) - var(--spacing));
    box-shadow: 0 0 0 1px var(--image-line);
  }
  .live:has(:global(canvas:focus[data-keyboard-focus])) {
    outline: 2px solid var(--focus);
    outline-offset: -2px;
  }
  .zoomed {
    cursor: grab;
  }
  .measuring {
    cursor: crosshair;
  }
  .panning {
    cursor: grabbing;
  }
  .channel-label {
    position: absolute;
    pointer-events: none;
    inset-inline: 0.75rem;
    top: calc(var(--ui-md) + 1.25rem);
    color: var(--on-image);
    text-shadow: 0 1px 3px var(--image-bg);
    font-size: 0.8rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
</style>
