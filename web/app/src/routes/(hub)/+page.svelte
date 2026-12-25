<script lang="ts">
  import HubAppBar from '$lib/ui/shell/app-bar/HubAppBar.svelte';
  import { useHub } from '$lib/ui/shell/context';
  import StatusDot, { stationDot } from '$lib/ui/shell/StatusDot.svelte';
  import { STATION_WINDOW, windowLink } from '$lib/ui/shell/windows.svelte';

  import StationInstruments from './StationInstruments.svelte';

  const hub = useHub();
</script>

<div class="flex h-full min-w-180 flex-col">
  <HubAppBar content={{ crumbs: [{ label: 'Home' }] }} />
  <div class="page-body max-w-7xl">
    <h1 class="sr-only">Home</h1>
    <ul class="flex flex-col gap-5">
      {#each hub.stations as station (station.id)}
        {@const home = `/stations/${station.id}`}
        {@const status = stationDot(station.online, station.status, station.activities)}
        {@const connection = station.online ? 'Online' : 'Offline'}
        <li class="flex flex-col gap-2">
          <header class="flex items-baseline gap-3">
            <h2 class="page-title min-w-0 truncate">
              <a
                {...windowLink(STATION_WINDOW, home)}
                class="underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
                aria-label={`${station.name}, opens in the Station tab`}>{station.name}</a
              >
            </h2>
            <span class="flex shrink-0 items-center gap-1.5 text-sm text-fg-muted">
              <StatusDot tone={station.online ? 'ok' : 'off'} word={connection} />{connection}
            </span>
            {#if !station.session && (station.status === 'opening' || station.status === 'faulted')}
              <span class="flex items-center gap-1.5 text-sm"><StatusDot {...status} />{status.word}</span>
            {/if}
            {#if station.host}<span class="ml-auto truncate text-sm text-fg-muted">{station.host}</span>{/if}
          </header>
          {#if station.online}
            <StationInstruments {station} {status} />
          {/if}
        </li>
      {:else}
        <li class="text-sm text-fg-muted">{hub.feed.state === 'connected' ? 'No stations' : 'Waiting for the Hub…'}</li>
      {/each}
    </ul>
  </div>
</div>
