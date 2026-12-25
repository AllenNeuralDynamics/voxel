<script lang="ts">
  import type { Snippet } from 'svelte';

  import Group from './Group.svelte';
  import Layers from './Layers.svelte';
  import Settings from './Settings.svelte';

  let { children }: { children?: Snippet } = $props();
</script>

<Group label="Display">
  <Settings />
  <Layers />
  {@render children?.()}
</Group>
