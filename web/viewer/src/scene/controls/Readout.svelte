<script lang="ts">
  import type { Snippet } from 'svelte';

  import type { Hit } from '../layer';
  import { useFeature } from './display.svelte';
  import { tooltipPosition } from './hover';

  let {
    format,
    children
  }: {
    format?: (hit: Hit) => string | undefined;
    children?: Snippet<[hit: Hit, label: string | undefined]>;
  } = $props();
  const viewer = useFeature('labels');
  const hit = $derived(viewer.view.display.labels && !viewer.controls.openPanel ? viewer.cursor?.hit : undefined);
  const key = $derived(hit && JSON.stringify([hit.layerId, hit.itemId, hit.index]));
  const label = $derived(hit && (format?.(hit) ?? viewer.readout));
  let anchor = $state.raw<readonly [number, number]>();
  let availableHeight = $state(0);
  let width = $state(0);
  let height = $state(0);
  const position = $derived(anchor && tooltipPosition(anchor, width, height, viewer.width, availableHeight));

  // A new surface point on the same item shouldn't reset the delay or move the label.
  $effect(() => {
    if (!key) return;
    const timer = window.setTimeout(() => (anchor = viewer.cursor?.screen), 300);
    function dismiss() {
      window.clearTimeout(timer);
      anchor = undefined;
    }
    function escape(event: KeyboardEvent) {
      if (event.key === 'Escape') dismiss();
    }
    const canvas = viewer.canvas;
    const controller = new AbortController();
    canvas.addEventListener('pointerdown', dismiss, { signal: controller.signal });
    canvas.ownerDocument.addEventListener('keydown', escape, { signal: controller.signal });
    return () => {
      controller.abort();
      dismiss();
    };
  });

  // Move out of the way if the pointer crosses the tooltip on a large footprint.
  $effect(() => {
    if (!position) return;
    const point = viewer.cursor?.screen;
    if (!point) return;
    const dx = point[0] - position.left;
    const dy = point[1] - position.top;
    if (dx >= -4 && dx <= width + 4 && dy >= -4 && dy <= height + 4) anchor = point;
  });
</script>

<div
  aria-live="polite"
  class="bounds pointer-events-none absolute inset-x-0 top-0"
  class:outlines={viewer.fallback}
  bind:clientHeight={availableHeight}
>
  {#if hit && position && (children || label)}
    <div
      role="tooltip"
      class="tip absolute frame-overlay px-2.5 py-1.5 text-sm wrap-anywhere text-fg"
      bind:offsetWidth={width}
      bind:offsetHeight={height}
      style:left={position.left + 'px'}
      style:top={position.top + 'px'}
      style:visibility={width && height ? 'visible' : 'hidden'}
    >
      {#if children}
        {@render children(hit, label)}
      {:else}
        {label}
      {/if}
    </div>
  {/if}
</div>

<style>
  /* Narrow panes and the outlines warning put coordinates one row above the scale. */
  .bounds {
    bottom: calc(var(--scene-inset) + 3.5rem);
  }
  @container (width >= 36rem) {
    .bounds:not(.outlines) {
      bottom: calc(var(--scene-inset) + 2rem);
    }
  }
  .tip {
    width: max-content;
    max-width: min(18rem, 100% - 16px);
    max-height: calc(100% - 16px);
    overflow: hidden;
  }
  .tip:empty {
    display: none;
  }
</style>
