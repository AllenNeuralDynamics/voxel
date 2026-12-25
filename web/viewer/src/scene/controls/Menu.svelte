<script lang="ts">
  import type { Snippet } from 'svelte';

  import { ContextMenu } from '@voxel/kit';

  import { cameraPose, pan, zoom } from '../camera/camera';
  import { getViewer } from '../context';
  import type { Cursor } from '../scene';

  let { target, children }: { target: Cursor; children?: Snippet } = $props();
  const viewer = getViewer();
  const x = $derived(target.screen[0] - viewer.width / 2);
  const y = $derived(target.screen[1] - viewer.height / 2);
  const zoomed = $derived(zoom(viewer.camera, x, y, 2));
</script>

{@render children?.()}
<ContextMenu.Item disabled={zoomed.scale === viewer.camera.scale} onSelect={() => viewer.setPose(cameraPose(zoomed))}>
  Zoom in here
</ContextMenu.Item>
{#if viewer.tools.includes('pan')}
  <ContextMenu.Item onSelect={() => viewer.setPose(cameraPose(pan(viewer.camera, -x, -y)))}>
    Center here
  </ContextMenu.Item>
{/if}
<ContextMenu.Item disabled={!viewer.canFit} onSelect={() => viewer.fit()}>
  Fit all
  <ContextMenu.Shortcut aria-hidden="true">H</ContextMenu.Shortcut>
</ContextMenu.Item>
