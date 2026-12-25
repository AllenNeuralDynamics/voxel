<script lang="ts">
  import { useAppBar } from '$lib/ui/shell/app-bar/app-bar.svelte';

  // The layout draws the list.
  useAppBar(() => ({ crumbs: [{ label: 'Devices' }] }));
</script>
