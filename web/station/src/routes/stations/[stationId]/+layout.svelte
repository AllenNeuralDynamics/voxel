<script lang="ts">
  import { onDestroy, onMount } from 'svelte';

  import {
    provideChannelPrefs,
    provideColormaps,
    provideFailures,
    provideInstrumentSelection,
    provideShownProfile,
    provideStationContext
  } from '$lib/context.svelte';
  import { handleFailures } from '@voxel/kit/failures';

  import type { LayoutProps } from './$types';

  let { children, params }: LayoutProps = $props();

  const station = provideStationContext();
  provideInstrumentSelection(station, () => params);
  provideChannelPrefs(station, provideColormaps());
  provideShownProfile(station);
  const failures = provideFailures(station);
  handleFailures((error, options) => failures.report(error, options));
  onMount(() => station.initialize(params.stationId));
  onDestroy(() => station.dispose());
</script>

{@render children()}
