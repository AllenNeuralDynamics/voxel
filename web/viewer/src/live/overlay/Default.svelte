<script lang="ts">
  import type { ComponentProps } from 'svelte';

  import Channels from './Channels.svelte';
  import Coordinates from './Coordinates.svelte';
  import Gizmo from './Gizmo.svelte';
  import Navigator from './Navigator.svelte';
  import ScaleBar from './ScaleBar.svelte';
  import Toolbar from './Toolbar.svelte';

  let { coordinates }: { coordinates?: boolean | ComponentProps<typeof Coordinates>['unit'] } = $props();
</script>

<Toolbar />
<Gizmo />
<ScaleBar />
<Navigator />
{#if coordinates}<Coordinates unit={coordinates === true ? undefined : coordinates} />{/if}
<Channels />
