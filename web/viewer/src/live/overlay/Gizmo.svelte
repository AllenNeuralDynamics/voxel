<script lang="ts">
  import type { GizmoStyle } from '../../controls/gizmo/geometry';
  import Gizmo from '../../controls/gizmo/Gizmo.svelte';
  import * as Overlay from '../../overlay';
  import { useControl } from '../context';
  import { planeAxes } from './gizmo';

  let {
    variant,
    edge = 'top',
    align = 'end',
    ...item
  }: Overlay.IntrinsicItemProps & { variant?: GizmoStyle } = $props();
  const viewer = useControl('gizmo');
  const axes = $derived(planeAxes(viewer.plane.geometry));
  const style = $derived(variant ?? viewer.plane.display.gizmo.get());
</script>

{#if style !== 'off'}
  <Overlay.Item id="gizmo" label="orientation gizmo" {edge} {align} {...item}>
    <div class="indicator">
      <Gizmo {axes} variant={style} />
    </div>
  </Overlay.Item>
{/if}

<style>
  .indicator {
    display: flex;
    pointer-events: none;
    filter: drop-shadow(0 1px 2px var(--image-bg));
  }
  @container live (width < 16rem) or (height < 19rem) or ((width < 22rem) and (height < 24rem)) {
    .indicator {
      display: none;
    }
  }
</style>
