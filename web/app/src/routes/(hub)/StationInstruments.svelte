<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import type { InstrumentsListResponse, ListedStation } from '$lib/api/generated';
  import { queries } from '$lib/api/queries';
  import StatusDot, { type DotState } from '$lib/ui/shell/StatusDot.svelte';
  import { STATION_WINDOW, windowLink } from '$lib/ui/shell/windows.svelte';

  let { station, status }: { station: ListedStation; status: DotState } = $props();

  // The parent keys each online station by ID. Live status changes keep its inventory request in flight.
  const id = $derived(station.id);
  const inventory = createQuery(() => ({
    ...queries.instruments(id),
    select: installed
  }));

  function installed(folders: InstrumentsListResponse) {
    return Object.keys(folders).sort((a, b) => a.localeCompare(b));
  }
</script>

{#if inventory.isPending}
  <p class="text-sm text-fg-muted">Loading instruments…</p>
{:else if inventory.data}
  <ul class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,16rem),1fr))] gap-2.5">
    {#each inventory.data as name (name)}
      {@const state = station.session?.instrument_name === name ? status : { tone: 'closed' as const, word: 'Closed' }}
      <li>
        <a
          {...windowLink(STATION_WINDOW, `/stations/${station.id}/instruments/${encodeURIComponent(name)}/run`)}
          class="relative flex h-full flex-col gap-0.5 frame-raised-link px-3 py-2 focus-visible:outline-2 focus-visible:outline-focus"
        >
          <span class="truncate" title={name}>{name}</span>
          <span class="sr-only">on {station.name}, opens in the Station tab</span>
          <span class="flex items-center gap-1.5 text-sm text-fg-muted">
            <StatusDot {...state} />{state.word}
          </span>
        </a>
      </li>
    {:else}
      <li class="text-sm text-fg-muted">No instruments</li>
    {/each}
  </ul>
{:else}
  <p class="text-sm text-fg-muted">Instrument list unavailable</p>
{/if}
