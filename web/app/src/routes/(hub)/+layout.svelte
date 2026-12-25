<script lang="ts">
  import { afterNavigate } from '$app/navigation';
  import { page } from '$app/state';
  import { Prefs } from '$lib/ui/prefs';
  import { describeConnection } from '$lib/ui/shell/connection';
  import ConnectionCell from '$lib/ui/shell/ConnectionCell.svelte';
  import { type HubLayout, provideHubLayout, useHub } from '$lib/ui/shell/context';
  import LogoMenu from '$lib/ui/shell/LogoMenu.svelte';
  import OperatorDialog from '$lib/ui/shell/OperatorDialog.svelte';
  import * as Rail from '$lib/ui/shell/rail';
  import StatusBar from '$lib/ui/shell/StatusBar.svelte';
  import { HUB_WINDOW } from '$lib/ui/shell/windows.svelte';
  import { History, House, Specimen } from '@voxel/kit/icons';

  import { runPlaceHref, RUNS } from './runs/navigation';
  import { samplePlaceHref, SAMPLES } from './samples/navigation';

  // The hub tab: the hub's own pages. A station shows in the station tab, which a pick here opens or brings forward.
  let { children } = $props();

  const hub = useHub();
  const layout = $state<HubLayout>({});
  provideHubLayout(layout);
  window.name = HUB_WINDOW;
  const connection = $derived(describeConnection(hub.feed, 'hub'));

  const PLACES = [
    { base: '/', label: 'Home', icon: House, preferenceKey: '/' },
    { ...RUNS, icon: History, restore: runPlaceHref },
    { ...SAMPLES, icon: Specimen, restore: samplePlaceHref }
  ];
  afterNavigate(() => {
    const { pathname, search } = page.url;
    const place = PLACES.find(({ base }) => pathname === base || pathname.startsWith(base + '/'));
    if (place) Prefs.hubPlaces.set({ ...Prefs.hubPlaces.get(), [place.preferenceKey]: pathname + search });
  });
</script>

<svelte:head>
  <title>{connection.prefix}Voxel</title>
</svelte:head>

<div
  class="grid h-screen w-screen grid-cols-[auto_1fr] grid-rows-[minmax(0,1fr)_auto] overflow-x-auto overflow-y-hidden bg-shell text-fg"
  data-connection={connection.tone}
>
  <div class="row-span-2 grid grid-rows-[auto_minmax(0,1fr)_auto]">
    <div class="app-bar w-rail justify-center border-r px-1.5">
      <LogoMenu />
    </div>
    <Rail.Root aria-label="Places">
      <Rail.Group>
        {#each PLACES as item (item.base)}
          {@const saved = Prefs.hubPlaces.get()[item.preferenceKey]}
          <Rail.Item
            label={item.label}
            icon={item.icon}
            href={'restore' in item ? item.restore(saved) : (saved ?? item.base)}
          />
        {/each}
      </Rail.Group>
      <ul class="mt-auto flex flex-col">
        <OperatorDialog />
      </ul>
    </Rail.Root>
    <ConnectionCell feed={hub.feed} of="hub" />
  </div>
  <main class="relative min-h-0 bg-pane">
    {@render children()}
  </main>
  {#if !layout.directory?.visible}
    <StatusBar feed={hub.feed} of="hub" />
  {/if}
</div>
