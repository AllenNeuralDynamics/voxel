<script lang="ts">
  import { page } from '$app/state';
  import { HUB_WINDOW, LIVE_WINDOW, STATION_WINDOW, windowLink } from '$lib/ui/shell/windows.svelte';
  import { buttonVariants, VoxelLogo } from '@voxel/kit';

  const notFound = $derived(page.status === 404);
  const heading = $derived(page.error?.heading ?? (notFound ? 'Page not found' : 'Something went wrong'));
  const station = $derived(page.error?.station);

  // A bookmark in an unnamed tab can continue here. Keep the app's named tabs in their own workspaces.
  const hubTab = window.name === STATION_WINDOW || window.name === LIVE_WINDOW;
  const stationTab = window.name === HUB_WINDOW || window.name === LIVE_WINDOW;
  const hub = hubTab ? windowLink(HUB_WINDOW, '/') : { href: '/' };
</script>

<svelte:head>
  <title>{heading} · Voxel</title>
</svelte:head>

<div class="flex h-dvh flex-col bg-pane text-fg">
  <header class="app-bar px-inset">
    <a {...hub} class="flex items-center gap-2 font-medium" aria-label="Voxel Hub">
      <VoxelLogo class="size-6" />Voxel
    </a>
  </header>
  <main class="page-body flex max-w-lg flex-col gap-4">
    <div>
      <p class="font-mono text-sm text-fg-muted">{page.status}</p>
      <h1 class="text-lg font-medium">{heading}</h1>
    </div>
    {#if page.error?.message && (!notFound || page.error.heading)}
      <p class="wrap-anywhere">{page.error.message}</p>
    {/if}
    <div class="flex flex-wrap gap-2">
      {#if !notFound}
        <a class={buttonVariants()} href={page.url.href} data-sveltekit-reload>Retry</a>
      {:else if station}
        {@const home = `/stations/${encodeURIComponent(station.id)}`}
        <a
          {...stationTab ? windowLink(STATION_WINDOW, home) : { href: home }}
          class={buttonVariants({ class: 'max-w-full' })}
          aria-label={stationTab ? `Go to ${station.name} in the Station tab` : undefined}
        >
          <span class="truncate">Go to {station.name}</span>
        </a>
      {/if}
      <a
        {...hub}
        class={buttonVariants({ variant: station || !notFound ? 'secondary' : 'default' })}
        aria-label={hubTab ? 'Go to Hub in the Hub tab' : undefined}>Go to Hub</a
      >
    </div>
  </main>
</div>
