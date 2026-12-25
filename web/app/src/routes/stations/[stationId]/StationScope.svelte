<script lang="ts">
  import { onDestroy, type Snippet, untrack } from 'svelte';

  import { Station } from '$lib/models/station.svelte';
  import { provideColormaps, Colormaps } from '$lib/ui/colormaps.svelte';
  import { useFailures } from '$lib/ui/diagnostics/failures.svelte';
  import { ChannelPrefs } from '$lib/ui/live/area/channel-prefs.svelte';
  import { useHub, provideStation, provideStopConfirmation } from '$lib/ui/shell/context';
  import { provideInstrumentSelection, InstrumentSelection } from '$lib/ui/shell/selection.svelte';

  // What the pages of 1 station share: the station, with its feed, and their screen state. The station layout makes a
  // new scope for each station id, so the id never changes here, and nothing of the last station stays.
  let { params, children }: { params: { stationId: string; instrument?: string }; children: Snippet } = $props();

  const hub = useHub();
  const station = provideStation(
    new Station(
      hub,
      untrack(() => params.stationId)
    )
  );
  provideInstrumentSelection(new InstrumentSelection(station, () => params));
  const stopConfirmation = $state({ acquisitionId: null });
  provideStopConfirmation(stopConfirmation);
  const colormaps = provideColormaps(new Colormaps());
  $effect(() => {
    const source = station.session?.areaImaging;
    if (!source) return;
    source.display = new ChannelPrefs(source, colormaps);
    return () => {
      source.display = undefined;
    };
  });

  const failures = useFailures();
  $effect(() => {
    void station.session?.id;
    untrack(() => failures.clear());
  });
  onDestroy(() => failures.clear());
</script>

{@render children()}
