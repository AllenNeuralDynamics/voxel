<script lang="ts">
  import type { Snippet } from 'svelte';

  import { ContextMenu } from '@voxel/kit';

  import { getPanel, getViewer } from '../context';
  import type { MenuTarget } from '../source';

  let { target, children }: { target: MenuTarget; children?: Snippet } = $props();
  const panel = getPanel();
  const viewer = getViewer();
</script>

{@render children?.()}
<ContextMenu.Item disabled={!panel.canZoomIn} onSelect={() => panel.zoomIn(target.point)}>
  Zoom in here
</ContextMenu.Item>
{#if viewer.plane.zoomed}
  <ContextMenu.Item onSelect={() => viewer.plane.moveTo(target.point)}>Center here</ContextMenu.Item>
  <ContextMenu.Item onSelect={() => viewer.plane.fit()}>
    Fit image
    <ContextMenu.Shortcut aria-hidden="true">H</ContextMenu.Shortcut>
  </ContextMenu.Item>
{/if}
