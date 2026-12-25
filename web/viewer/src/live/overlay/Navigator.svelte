<script lang="ts">
  import * as Overlay from '../../overlay';
  import { liveCanvas } from '../canvas.svelte';
  import { useControl } from '../context';

  let { edge = 'bottom', align = 'end', ...item }: Overlay.IntrinsicItemProps = $props();
  const viewer = useControl('navigator');
  const panel = $derived(viewer.active);
  const renderer = $derived(viewer.renderer);
  const extent = $derived(viewer.plane.extent);
  const box = $derived(panel?.viewport.box);
  let width = $state(0);
  let height = $state(0);
  let dragging = $state<number>();
  function move(event: PointerEvent & { currentTarget: HTMLButtonElement }) {
    if (event.pointerId !== dragging) return;
    const rect = event.currentTarget.getBoundingClientRect();
    viewer.plane.moveTo([
      extent.left + ((event.clientX - rect.left) * extent.width) / rect.width,
      extent.top + ((event.clientY - rect.top) * extent.height) / rect.height
    ]);
  }
</script>

{#if viewer.plane.display.navigator && panel && renderer && box}
  <Overlay.Item id="navigator" label="navigator" {edge} {align} {...item}>
    <button
      type="button"
      class="navigator frame-overlay"
      class:invisible={!viewer.plane.zoomed}
      aria-label="Image navigator, activate to fit image"
      title="Drag to pan, double-click to fit"
      style:--aspect={extent.width / extent.height}
      bind:clientWidth={width}
      bind:clientHeight={height}
      onclick={(event) => {
        // A pointer click moves the viewport. Double-click or keyboard activation fits the image.
        if (event.detail === 1) return;
        viewer.plane.fit();
        panel.focus();
      }}
      onpointerdown={(event) => {
        if (event.button !== 0) return;
        panel.activate();
        dragging = event.pointerId;
        event.currentTarget.setPointerCapture(event.pointerId);
        move(event);
      }}
      onpointermove={move}
      onlostpointercapture={() => (dragging = undefined)}
    >
      {#if viewer.plane.zoomed}
        <canvas
          class="pointer-events-none block size-full bg-image"
          aria-hidden="true"
          {@attach liveCanvas(renderer, () => ({ draws: panel.draws, box: extent, width, height }))}
        ></canvas>
        <i
          class="pointer-events-none absolute -translate-1/2"
          style:left="{((box.left + box.width / 2 - extent.left) * 100) / extent.width}%"
          style:top="{((box.top + box.height / 2 - extent.top) * 100) / extent.height}%"
          style:width="max(12px, {(box.width * 100) / extent.width}%)"
          style:height="max(12px, {(box.height * 100) / extent.height}%)"
        ></i>
      {/if}
    </button>
  </Overlay.Item>
{/if}

<style>
  .navigator {
    position: relative;
    width: min(clamp(7rem, 17cqi, 9rem), 20cqb * var(--aspect));
    aspect-ratio: var(--aspect);
    overflow: hidden;
    cursor: grab;
    touch-action: none;
  }
  .navigator:active {
    cursor: grabbing;
  }
  .navigator i {
    box-shadow:
      inset 0 0 0 1px var(--on-image),
      0 0 0 1px var(--image-card);
  }
  @container live (height < 22rem) or ((width < 30rem) and (height < 29rem)) {
    .navigator {
      display: none;
    }
  }
</style>
