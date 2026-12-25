<script lang="ts">
  import type { ComponentProps } from 'svelte';

  import ToolbarAction from '../../controls/ToolbarAction.svelte';
  import { getViewer } from '../context';

  let props: Omit<ComponentProps<typeof ToolbarAction>, 'tooltip'> = $props();
  const viewer = getViewer();
</script>

<ToolbarAction {...props} tooltip={viewer.fullscreen ? 'native' : viewer.controls.openPanel ? 'off' : 'default'} />
