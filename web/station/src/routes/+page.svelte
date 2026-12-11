<script lang="ts">
  import { onMount } from 'svelte';

  import { goto } from '$app/navigation';
  import { type ListedStation, listStations } from '$lib/core/stations';
  import LinkRows from '$lib/shell/LinkRows.svelte';
  import PlainPage from '$lib/shell/PlainPage.svelte';
  let stations = $state<ListedStation[] | null>(null);
  let failed = $state(false);

  // A server with 1 station opens it; with more, the window picks one.
  onMount(async () => {
    try {
      const items = await listStations();
      if (items.length === 1) await goto(`/stations/${items[0].id}`, { replaceState: true });
      else stations = items;
    } catch {
      failed = true;
    }
  });
</script>

{#if failed}
  <PlainPage heading="No station server at this address">
    <LinkRows rows={[{ label: 'Try again', href: '/', reload: true }]} />
  </PlainPage>
{:else if stations}
  <PlainPage heading={stations.length ? 'Stations' : 'No stations'}>
    <LinkRows
      rows={stations.map((station) => ({
        label: station.name,
        href: `/stations/${station.id}`,
        note: station.online ? 'Online' : 'Offline',
        alert: !station.online
      }))}
    />
  </PlainPage>
{/if}
