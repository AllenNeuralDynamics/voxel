<script lang="ts">
  import ScaleBar from '../../controls/ScaleBar.svelte';
  import * as Overlay from '../../overlay';
  import { useFeature } from '../controls/display.svelte';

  let { edge = 'bottom', align = 'start', ...item }: Overlay.IntrinsicItemProps = $props();
  const viewer = useFeature('scale');
</script>

<Overlay.Item id="scale" label="scale bar" {edge} {align} {...item}>
  {#if viewer.view.display.scale}
    <ScaleBar pixelsPerMicron={viewer.camera.scale} availableWidth={viewer.width} />
  {/if}
</Overlay.Item>
