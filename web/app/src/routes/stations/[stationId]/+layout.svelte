<script lang="ts">
  import type { LayoutProps } from './$types';
  import StationScope from './StationScope.svelte';

  let { children, params }: LayoutProps = $props();
</script>

<!-- SvelteKit keeps this layout when only the station in the address changes, so each station gets its own scope. -->
{#key params.stationId}
  <StationScope {params}>
    {@render children()}
  </StationScope>
{/key}
