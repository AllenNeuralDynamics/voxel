<script lang="ts">
  import type { ComponentProps } from 'svelte';

  import Coordinates from '../../controls/Coordinates.svelte';
  import * as Overlay from '../../overlay';
  import { useControl } from '../context';

  let {
    unit,
    edge = 'right',
    align = 'end',
    ...item
  }: Overlay.IntrinsicItemProps & { unit?: ComponentProps<typeof Coordinates>['unit'] } = $props();
  const viewer = useControl('coordinates');
  const position = $derived(viewer.hovered?.position);
</script>

{#if viewer.plane.display.coordinates && viewer.plane.calibrated}
  <Overlay.Item id="coordinates" label="coordinates" {edge} {align} {...item}>
    <div class="readout" class:invisible={!position}>
      <Coordinates
        class="flex-col [align-items:var(--overlay-x)] text-xs"
        axes={['X', 'Y', 'Z']}
        position={position ? [position.x, position.y, position.z] : [0, 0, 0]}
        {unit}
      />
    </div>
  </Overlay.Item>
{/if}

<style>
  .readout {
    min-width: 6rem;
    pointer-events: none;
    filter: drop-shadow(0 1px 2px var(--image-bg));
  }
  @container live (height < 17rem) or ((width < 30rem) and (height < 22rem)) {
    .readout {
      display: none;
    }
  }
</style>
