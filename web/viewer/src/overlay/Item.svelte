<script module lang="ts">
  import type { Align, Edge } from './layout';
  import type { Resize } from './sizing';

  /** Viewer overlays supply their own destination defaults, content and size ranges. */
  export interface ItemProps {
    /** Provide a stable id to remember placement across mounts. */
    id?: string;
    /** Accessible name used by the move and resize grips. */
    label?: string;
    edge?: Edge;
    align?: Align;
    movable?: boolean;
    resizable?: Resize;
  }

  /** Intrinsically sized controls have no user-adjustable dimensions. */
  export type IntrinsicItemProps = Omit<ItemProps, 'resizable'>;
</script>

<script lang="ts" generics="R extends SizeRange = SizeRange">
  import { onMount, type Snippet } from 'svelte';
  import { prefersReducedMotion } from 'svelte/motion';

  import { Button, Popover } from '@voxel/kit';

  import { getOverlay } from './context';
  import { resizeCorner } from './interaction';
  import { edges, alignments, opposite, type Item } from './layout';
  import { fixed, type SizeRange } from './sizing';

  const uid = $props.id();
  let {
    id = uid,
    label = 'panel',
    edge,
    align = 'center',
    movable = false,
    resizable = false,
    ranges = [],
    sizeKey,
    children
  }: ItemProps & {
    edge: Edge;
    /** Supply the permitted sizes for resizable items. Omit for intrinsic sizing. */
    ranges?: readonly R[];
    sizeKey?: string;
    children: Snippet<[{ edge: Edge; range: R }]>;
  } = $props();

  const overlay = getOverlay();
  let width = $state(0),
    height = $state(0);
  // Only intrinsic items feed their measured size back into the layout.
  // Observing a box the layout itself resizes creates a resize feedback loop.
  function measure(node: HTMLElement) {
    const observer = new ResizeObserver(() => {
      width = node.offsetWidth;
      height = node.offsetHeight;
    });
    observer.observe(node, { box: 'border-box' });
    return () => observer.disconnect();
  }
  const options = $derived(ranges.length ? ranges : width && height ? [fixed({ width, height })] : []);
  const item: Item = {
    get id() {
      return id;
    },
    get edge() {
      return edge;
    },
    get align() {
      return align;
    },
    get movable() {
      return movable;
    },
    get resizable() {
      return ranges.length > 0 && resizable;
    },
    get ranges() {
      return options;
    },
    get sizeKey() {
      return sizeKey;
    }
  };
  onMount(() => overlay.register(item));
  const frame = $derived(overlay.frame(id));
  const dock = $derived(overlay.position(id) ?? item);
  const side = $derived(dock.edge);
  const corner = $derived(resizeCorner(dock));
  let open = $state(false);
  let drag = $state.raw<{ pointer: number; x: number; y: number; resizing: boolean }>();
  let offset = $state.raw<{ x: number; y: number }>();
  let moved = false;
  let animation: Animation | undefined;

  function motion(node: HTMLElement) {
    if (!movable) return;
    let last: { x: number; y: number } | undefined;
    $effect(() => {
      if (!frame) return;
      const from = last;
      last = { x: frame.x + (offset?.x ?? 0), y: frame.y + (offset?.y ?? 0) };
      if (!from || offset || overlay.resizing || prefersReducedMotion.current) return;
      const dx = from.x - last.x,
        dy = from.y - last.y;
      if (dx || dy)
        animation = node.animate([{ transform: 'translate(' + dx + 'px,' + dy + 'px)' }, { transform: 'none' }], {
          duration: 150,
          easing: 'ease-out'
        });
    });
    return () => animation?.cancel();
  }

  function start(event: PointerEvent & { currentTarget: HTMLButtonElement }, resizing = false) {
    if (event.button !== 0 || !event.isPrimary || drag || !frame) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    animation?.cancel();
    moved = false;
    drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY, resizing };
  }
  function move(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.pointer) return;
    const x = event.clientX - drag.x,
      y = event.clientY - drag.y;
    if (!moved) {
      if (Math.hypot(x, y) < (drag.resizing ? 1 : 4)) return;
      moved = true;
      overlay.start(id, drag.resizing ? 'resize' : 'move');
    }
    if (drag.resizing) overlay.resize(x, y);
    else {
      offset = { x, y };
      overlay.preview(event.clientX, event.clientY);
    }
  }
  function finish(event?: PointerEvent) {
    if (!drag || (event && event.pointerId !== drag.pointer)) return;
    if (moved) overlay.finish(event?.type === 'pointerup');
    drag = undefined;
    offset = undefined;
  }
  function key(event: KeyboardEvent, resizing = false) {
    if (event.key === 'Escape' && drag) finish();
    else if (!drag && ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(event.key)) {
      const dx = Number(event.key === 'ArrowRight') - Number(event.key === 'ArrowLeft');
      const dy = Number(event.key === 'ArrowDown') - Number(event.key === 'ArrowUp');
      if (resizing) {
        const step = event.shiftKey ? 16 : 4;
        overlay.start(id, 'resize');
        overlay.resize(dx * step, dy * step);
        overlay.finish(true);
      } else if (event.shiftKey) overlay.move(id, dock, dx || dy);
      else overlay.move(id, { edge: dx ? (dx < 0 ? 'left' : 'right') : dy < 0 ? 'top' : 'bottom', align: dock.align });
    } else return;
    event.stopPropagation();
    event.preventDefault();
  }
</script>

<svelte:window onblur={() => finish()} />
<div
  class="item"
  class:natural={!ranges.length}
  class:moving={!!offset}
  class:horizontalOnly={resizable === 'horizontal'}
  class:verticalOnly={resizable === 'vertical'}
  style:--overlay-x={side === 'left' ? 'start' : side === 'right' ? 'end' : dock.align}
  style:--overlay-y={side === 'top' ? 'start' : side === 'bottom' ? 'end' : dock.align}
  style:visibility={!frame ? 'hidden' : undefined}
  style:left={'calc(var(--overlay-inset,0.75rem) + ' + (frame?.x ?? 0) + 'px)'}
  style:top={'calc(var(--overlay-inset,0.75rem) + ' + (frame?.y ?? 0) + 'px)'}
  style:width={ranges.length && frame ? frame.width + 'px' : undefined}
  style:height={ranges.length && frame ? frame.height + 'px' : undefined}
  style:transform={offset ? 'translate(' + offset.x + 'px,' + offset.y + 'px)' : undefined}
  {@attach ranges.length ? undefined : measure}
  {@attach motion}
>
  {@render children({ edge: side, range: ranges[frame?.index ?? 0] ?? ranges[0] })}
  {#if movable && frame}
    <span class="sr-only" id={uid}
      >Drag to move or click to choose a destination. Arrow keys change edges. Shift and arrows reorder.</span
    >
    <Popover.Root bind:open>
      <Popover.Trigger>
        {#snippet child({ props })}
          <button
            {...props}
            type="button"
            class="move-handle {opposite[side]}"
            aria-label="Move {label}, {side} {dock.align}"
            aria-describedby={uid}
            onpointerdown={(e) => start(e)}
            onpointermove={move}
            onpointerup={finish}
            onpointercancel={finish}
            onlostpointercapture={finish}
            onkeydowncapture={(e) => key(e)}
            onclickcapture={(e) => {
              if (moved && e.detail) e.stopImmediatePropagation();
            }}
          >
          </button>
        {/snippet}
      </Popover.Trigger>
      <Popover.Content
        side={opposite[side]}
        aria-label="Move {label}"
        class="grid grid-cols-[auto_repeat(3,1fr)] items-center gap-1 frame-overlay! p-2"
      >
        {#each edges as e (e)}
          <span class="px-1 text-sm capitalize">{e}</span>
          {#each alignments as a (a)}
            <Button
              variant="quiet"
              size="sm"
              class="capitalize"
              aria-label="{e} {a}"
              aria-pressed={e === side && a === dock.align}
              onclick={() => {
                open = false;
                overlay.move(id, { edge: e, align: a });
              }}>{a}</Button
            >
          {/each}
        {/each}
      </Popover.Content>
    </Popover.Root>
  {/if}
  {#if item.resizable && frame}
    <span class="sr-only" id="{uid}-size">Drag or use arrow keys to resize. Double-click or press Enter to reset.</span>
    <button
      type="button"
      class="resize-corner {corner}"
      aria-label="Resize {label} from {corner}"
      aria-describedby="{uid}-size"
      title="Resize {label}. Double-click to reset."
      onpointerdown={(e) => start(e, true)}
      onpointermove={move}
      onpointerup={finish}
      onpointercancel={finish}
      onlostpointercapture={finish}
      onkeydown={(e) => key(e, true)}
      onclick={(e) => {
        if (!e.detail) overlay.reset(id);
      }}
      ondblclick={() => overlay.reset(id)}
    ></button>
  {/if}
</div>

<style>
  .item {
    position: absolute;
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr);
    pointer-events: auto;
  }
  .natural {
    width: max-content;
    max-width: calc(100% - 2 * var(--overlay-inset, 0.75rem));
    grid-template: auto / minmax(0, 1fr);
    pointer-events: none;
  }
  @layer base {
    :where(.natural) > :global(*) {
      pointer-events: auto;
    }
  }
  .moving {
    z-index: 3;
    opacity: 0.85;
    will-change: transform;
  }
  /* Grips live on the perimeter. Keep the centre free for the content
     and the scrollbar, including when another item is just 12px away. */
  .move-handle,
  .resize-corner {
    position: absolute;
    display: grid;
    place-items: center;
    padding: 0;
    color: var(--fg-muted);
    touch-action: none;
    user-select: none;
    border-radius: var(--radius-xs);
    pointer-events: auto;
    opacity: 0.52;
    transition: opacity 100ms;
  }
  .item:hover :is(.move-handle, .resize-corner) {
    opacity: 0.78;
  }
  /* Scale only the marks so each target is the same size at rest. */
  .move-handle::after,
  .resize-corner::after {
    content: '';
    scale: 0.67;
    filter: drop-shadow(0 1px 1px var(--image-bg));
  }
  @media (prefers-reduced-motion: no-preference) {
    .move-handle::after,
    .resize-corner::after {
      transition: scale 120ms ease-out;
    }
  }
  .item :is(.move-handle, .resize-corner):is(:hover, :active, :focus-visible, [aria-expanded='true']) {
    color: var(--fg);
    opacity: 1;
    &::after {
      scale: 1;
    }
  }
  .move-handle {
    cursor: grab;
  }
  .move-handle:active {
    cursor: grabbing;
  }
  .move-handle::after {
    background: currentColor;
    border-radius: 4px;
  }
  .top,
  .bottom {
    left: 50%;
    translate: -50% 0;
    width: min(3.75rem, 52%);
    height: 14px;
  }
  .top::after,
  .bottom::after {
    width: min(2.25rem, 75%);
    height: 4px;
  }
  .left,
  .right {
    top: 50%;
    translate: 0 -50%;
    height: min(3.75rem, 52%);
    width: 14px;
  }
  .left::after,
  .right::after {
    width: 4px;
    height: min(2.25rem, 75%);
  }
  .top {
    top: -11px;
  }
  .bottom {
    bottom: -11px;
  }
  .left {
    left: -11px;
  }
  .right {
    right: -11px;
  }

  .resize-corner {
    width: 24px;
    height: 24px;
    cursor: nwse-resize;
    scale: var(--sx, 1) var(--sy, 1);
    clip-path: polygon(0 0, 100% 0, 100% 46%, 46% 100%, 0 100%);
  }
  /* Mirror the diagonal grip at the free corner. Keep its inner
     triangle clear of controls and of the scroll thumb. */
  .resize-corner::after {
    width: 12px;
    height: 12px;
    background: linear-gradient(
      135deg,
      transparent 26%,
      currentColor 26% 35%,
      transparent 35% 48%,
      currentColor 48% 57%,
      transparent 57%
    );
  }
  .top-left,
  .top-right {
    top: -11px;
  }
  .bottom-left,
  .bottom-right {
    bottom: -11px;
    --sy: -1;
  }
  .top-left,
  .bottom-left {
    left: -11px;
  }
  .top-right,
  .bottom-right {
    right: -11px;
    --sx: -1;
  }
  .bottom-left,
  .top-right {
    cursor: nesw-resize;
  }
  .horizontalOnly .resize-corner {
    cursor: ew-resize;
  }
  .verticalOnly .resize-corner {
    cursor: ns-resize;
  }
</style>
