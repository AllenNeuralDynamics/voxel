<script lang="ts">
  import ScaleBar from '../../controls/ScaleBar.svelte';
  import * as Overlay from '../../overlay';
  import { useControl } from '../context';

  let { edge = 'bottom', align = 'start', ...item }: Overlay.IntrinsicItemProps = $props();
  const viewer = useControl('scale');
  const panel = $derived(viewer.active);
</script>

<!-- Reserve the longest calibrated line so zooming never shifts the adjacent palette. -->
{#if panel && viewer.plane.calibrated && viewer.plane.display.scale}
  <Overlay.Item id="scale" label="scale bar" {edge} {align} {...item}>
    <div class="pointer-events-none w-[min(25cqi,110px)] drop-shadow-[0_1px_2px_var(--image-bg)]">
      <ScaleBar pixelsPerMicron={1 / panel.viewport.scale} availableWidth={Math.min(panel.width, viewer.width)} />
    </div>
  </Overlay.Item>
{/if}

<style>
  div {
    display: flex;
    justify-content: var(--overlay-x);
  }
  @container live (width < 28rem) and (height < 12.5rem) {
    div {
      display: none;
    }
  }
</style>
