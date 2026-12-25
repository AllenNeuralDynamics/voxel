<script lang="ts">
  import { type Snippet } from 'svelte';
  import { on } from 'svelte/events';
  import { SvelteMap, SvelteSet } from 'svelte/reactivity';

  import { unionBounds } from '../geometry/plane';
  import type { DeviceIssue } from '../gpu/device';
  import * as Overlay from '../overlay';
  import { provideViewer, type InspectionPanel, type PanelContext } from './context';
  import { toolShortcut } from './inspection';
  import Panel from './Panel.svelte';
  import type { Plane } from './plane.svelte';
  import type { Renderer } from './renderer';
  import { acquireRenderer } from './rendering';
  import { autoColumns, geometryKey, viewportRequest, type MenuTarget } from './source';

  let {
    plane,
    panel,
    menu,
    children,
    error
  }: {
    plane: Plane;
    panel?: Snippet<[panel: PanelContext]>;
    menu?: Snippet<[target: MenuTarget]>;
    children?: Snippet;
    error?: string | null;
  } = $props();
  let width = $state(0),
    height = $state(0);
  let renderer = $state.raw<Renderer>();
  let issue = $state.raw<DeviceIssue | null>(null);
  const grid = $derived(
    plane.layout === 'split' ? plane.cameras.map((id) => [id]) : plane.cameras.length ? [plane.cameras] : []
  );
  const panels = new SvelteSet<InspectionPanel>();
  let selected = $state.raw<InspectionPanel>();
  const active = $derived(selected && panels.has(selected) ? selected : panels.values().next().value);
  const hovered = $derived([...panels].find((panel) => panel.cursor));
  provideViewer({
    panels,
    mounted: new SvelteMap(),
    get plane() {
      return plane;
    },
    get width() {
      return width;
    },
    get height() {
      return height;
    },
    get active() {
      return active;
    },
    set active(panel) {
      selected = panel;
    },
    get hovered() {
      return hovered;
    },
    get renderer() {
      return renderer;
    }
  });

  // Listen inside this viewer only. Channel editors and menus own their keyboard input.
  function shortcuts(root: HTMLElement) {
    return on(root, 'keydown', (event) => {
      const next = toolShortcut(event);
      if (!next || event.defaultPrevented) return;
      const target = event.target;
      if (!(target instanceof HTMLElement) || target.isContentEditable) return;
      if (
        target.closest('input, textarea, select, [role="textbox"], [role="combobox"], [role="menu"], [role="dialog"]')
      )
        return;
      event.preventDefault();
      event.stopPropagation();
      plane.tool = next;
      if (!(target instanceof HTMLCanvasElement)) active?.focus();
    });
  }

  const count = $derived(
    plane.columns === 'auto'
      ? autoColumns(
          grid.map(() => plane.extent.width / plane.extent.height),
          width,
          height
        )
      : Math.max(1, Math.min(plane.columns, grid.length))
  );
  const status = $derived(
    error ||
      (issue === 'disconnected'
        ? 'Reconnecting to the GPU…'
        : issue
          ? 'WebGPU is unavailable'
          : !grid.length
            ? 'No cameras on this plane'
            : '')
  );
  const placement = $derived(plane.display.placements[plane.layout]);

  $effect(() => {
    issue = null;
    const gpu = acquireRenderer(plane.source.images, (value) => (issue = value));
    renderer = gpu.renderer;
    return gpu.release;
  });

  // A republished calibration can have a new wire identity. Detail requests
  // must refer to the current geometry even when navigation is unchanged.
  $effect(() => {
    const { source, geometry } = plane;
    if (!source.requestViewport) return;
    const current = source.planes?.find((g) => geometryKey(g) === geometryKey(geometry)) ?? geometry;
    const report = viewportRequest(source, current);
    $effect(() => {
      const visible = [...panels].filter((p) => p.width && p.height);
      report(plane.zoomed && visible.length ? unionBounds(visible.map((p) => p.viewport.box)) : null);
    });
    return () => report(null);
  });
</script>

<section
  {@attach shortcuts}
  class="live relative size-full min-h-0 min-w-0 overflow-hidden bg-image text-on-image"
  aria-label="Live view"
  bind:clientWidth={width}
  bind:clientHeight={height}
>
  <div
    class="absolute inset-0 grid gap-px"
    style:grid-template-columns="repeat({count}, minmax(0,1fr))"
    style:grid-auto-rows="minmax(0,1fr)"
  >
    {#if renderer}
      {#each grid as cameras (JSON.stringify(cameras))}
        <Panel {renderer} {menu} {cameras} children={panel} />
      {/each}
    {/if}
  </div>
  <Overlay.Root bind:layout={() => placement.get(), (next) => placement.set(next)}>
    {@render children?.()}
  </Overlay.Root>
  <div
    class="pointer-events-none absolute inset-0 grid place-items-center p-4 text-center text-sm text-on-image-muted"
    role="status"
  >
    {status}
  </div>
</section>

<style>
  .live {
    container: live / size;
    --live-action: calc(var(--ui-md) - var(--spacing));
  }
</style>
