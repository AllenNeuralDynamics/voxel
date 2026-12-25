<script lang="ts">
  import { onMount } from 'svelte';
  import { on } from 'svelte/events';

  import type { StagePosition } from '$lib/api/feed/frames';
  import { captureGrid } from '$lib/ui/spatial/stage-motion';
  import { Scene } from '@voxel/viewer';

  import { opacityControl } from './LayerSettings.svelte';
  import { usePlan } from './plan.svelte';

  let { highlight }: { highlight: boolean } = $props();

  const viewer = Scene.useViewer();
  const plan = usePlan();
  const { session } = $derived(plan);
  const id = 'capture-grid';
  const defaultOpacity = 0.25;
  const layer = viewer.view.layer(id, { visible: false, opacity: defaultOpacity });
  const opacity = {
    get: () => Math.round(layer.opacity * 100),
    set: (value: number) => (layer.opacity = value / 100),
    reset: () => (layer.opacity = defaultOpacity)
  };
  let over = $state(false);
  let alt = $state(false);
  onMount(() => {
    const enter = on(viewer.canvas, 'pointerenter', (event) => {
      over = true;
      alt = event.altKey;
    });
    const leave = on(viewer.canvas, 'pointerleave', () => (over = false));
    return () => {
      enter();
      leave();
    };
  });

  // Freeze the origin during an Alt preview or a cell menu, even if the stage moves.
  let origin = $state.raw<StagePosition>();
  $effect.pre(() => {
    if (!session || (!viewer.menuTarget && !(over && alt))) origin = undefined;
    else if (!viewer.menuTarget || layer.visible) origin ??= session.stage.completePosition;
  });
  const shown = $derived(layer.visible || !!origin);
  const grid = $derived.by(() => {
    const at = origin ?? session?.stage.completePosition;
    const tile = session?.newTaskTile;
    if (session && at && tile) return captureGrid(plan.scanAxis, at, tile, session.stage.limits);
  });
  const picked = $derived.by(() => {
    if (!shown || !grid) return;
    const cursor = viewer.menuTarget ?? viewer.cursor;
    if (!cursor) return;
    const point = viewer.intersectPlane(cursor.screen, grid.plane);
    if (point) return grid.cell(point);
  });

  export function menuCell() {
    return viewer.menuTarget && picked?.target;
  }

  // Project the tiling plane at the stage's scan depth.
  // The outline alone remains when the plane turns edge-on.
  const projection = $derived.by(() => {
    if (!grid) return;
    const { u, v, plane, corner, indices } = grid;
    const point = (i: number, j: number) => viewer.project(corner(i, j));
    const outline = (a: number, b: number, c: number, d: number) =>
      `M${point(a, b)}L${point(c, b)}L${point(c, d)}L${point(a, d)}Z`;
    const lines = [outline(u.first, v.first, u.last + 1, v.last + 1)];
    const { width, height } = viewer;
    const corners = [
      [0, 0],
      [width, 0],
      [0, height],
      [width, height]
    ] as const;
    const visible = corners.flatMap((screen) => {
      const p = viewer.intersectPlane(screen, plane);
      return p ? [indices(p)] : [];
    });
    // Limit the work to the viewport. Omit lines too close together to resolve.
    function divisions(axis: number, first: number, last: number, line: (index: number) => string) {
      const values = visible.map((p) => p[axis]);
      const low = Math.max(first + 1, Math.ceil(Math.min(...values)));
      const high = Math.min(last, Math.floor(Math.max(...values)));
      if (high - low > (width + height) / 3) return;
      for (let i = low; i <= high; i++) lines.push(line(i));
    }
    divisions(0, u.first, u.last, (i) => `M${point(i, v.first)}L${point(i, v.last + 1)}`);
    divisions(1, v.first, v.last, (j) => `M${point(u.first, j)}L${point(u.last + 1, j)}`);
    return { path: lines.join(''), outline };
  });
</script>

<svelte:window
  onkeydown={(event) => {
    if (event.key === 'Alt' && !event.repeat && !event.isComposing) alt = true;
  }}
  onkeyup={(event) => {
    if (event.key === 'Alt') alt = false;
  }}
  onblur={() => (alt = false)}
/>

{#snippet draw()}
  {#if projection}
    <svg class="pointer-events-none absolute inset-0 size-full text-on-image" aria-hidden="true">
      <path d={projection.path} stroke="currentColor" fill="none" opacity={layer.opacity} />
      {#if picked && highlight}
        {@const { i, j } = picked}
        <path
          d={projection.outline(i, j, i + 1, j + 1)}
          fill="currentColor"
          fill-opacity={layer.opacity * 0.3}
          stroke="currentColor"
          stroke-opacity={Math.min(1, layer.opacity * 2)}
        />
      {/if}
    </svg>
  {/if}
{/snippet}

<Scene.Layer
  {id}
  label="Capture grid"
  shortcut="Alt"
  grid={shown && grid ? draw : undefined}
  bind:visible={() => shown, (value) => (layer.visible = value)}
>
  {#snippet settings()}
    {@render opacityControl(opacity, 'Capture grid opacity')}
    {#if !grid}
      <p class="text-sm text-fg-muted">No capture area available</p>
    {/if}
  {/snippet}
</Scene.Layer>
