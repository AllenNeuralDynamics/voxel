<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';
  import { getAbortSignal } from 'svelte';

  import { goto } from '$app/navigation';
  import { match } from '$app/paths';
  import { queries } from '$lib/api/queries';
  import { Prefs } from '$lib/ui/prefs';
  import { useStation } from '$lib/ui/shell/context';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import { Button } from '@voxel/kit';

  const station = useStation();
  const selection = useInstrumentSelection();

  const inventory = createQuery(() => ({
    ...queries.instruments(station.id),
    enabled: station.feed.state === 'connected' && !!station.info
  }));

  // Prefer the saved page, then the current session, then the first installed folder.
  $effect(() => {
    if (!station.info || inventory.isPending) return;
    const names = Object.keys(inventory.data ?? {}).sort();
    const place = Prefs.stationPlaces.get()[station.id];
    const encodedName = place?.split('/')[1];
    const placed = names.find((name) => encodeURIComponent(name) === encodedName);
    if (placed) {
      // A retired page still identifies the instrument to reopen.
      const href = `/stations/${station.id}/${place}`;
      const signal = getAbortSignal();
      void match(href).then((route) => {
        if (!signal.aborted) void goto(route ? href : selection.href(placed, 'run'), { replaceState: true });
      });
      return;
    }
    const name = station.session?.instrument.name ?? names[0];
    if (name) void goto(selection.href(name, 'run'), { replaceState: true });
  });
</script>

<div class="page-body">
  <h1 class="sr-only">Station</h1>
  {#if inventory.isError}
    <p class="text-sm text-fg-muted">Instrument list unavailable</p>
    <Button size="sm" variant="secondary" onclick={() => inventory.refetch()}>Retry</Button>
  {:else if inventory.isPending}
    <p class="text-sm text-fg-muted">Loading instruments…</p>
  {:else if !Object.keys(inventory.data).length}
    <p class="text-sm text-fg-muted">No instruments installed</p>
    <Button size="sm" variant="secondary" onclick={() => inventory.refetch()}>Refresh</Button>
  {/if}
</div>
