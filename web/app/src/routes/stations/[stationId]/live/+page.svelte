<script lang="ts">
  import { onDestroy, onMount } from 'svelte';

  import { LiveDock } from '$lib/ui/live/live-dock.svelte';
  import LivePane from '$lib/ui/live/LivePane.svelte';
  import { describeConnection } from '$lib/ui/shell/connection';
  import { useStation } from '$lib/ui/shell/context';
  import { LAYOUT, useStageBar } from '$lib/ui/shell/layout';
  import LogoMenu from '$lib/ui/shell/LogoMenu.svelte';
  import StationMenu from '$lib/ui/shell/StationMenu.svelte';
  import { Breadcrumb } from '@voxel/kit';
  import { LayoutDashboard } from '@voxel/kit/icons';

  import type { PageProps } from './$types';

  let { params }: PageProps = $props();

  const station = useStation();
  const stageBar = useStageBar('live');
  const home = $derived(`/stations/${params.stationId}`);
  const workspace = LiveDock.workspace();
  onDestroy(() => workspace.dispose());

  // Only the workspace opens this window; a typed address goes to the workspace.
  onMount(() => {
    if (!workspace.connected) location.replace(home);
  });

  const open = $derived(station.session?.instrument.name ?? null);
  const connected = $derived(station.feed.state === 'connected');
  const connection = $derived(describeConnection(station.feed, 'station'));
  const openHome = $derived(`${home}/instruments/${encodeURIComponent(open ?? '')}`);
</script>

<svelte:head>
  <title>{connection.prefix}{open ? `${open} – Live – Voxel` : 'Live – Voxel'}</title>
</svelte:head>

{#if workspace.connected}
  <div class="h-screen w-screen overflow-x-auto overflow-y-hidden bg-shell text-fg" data-connection={connection.tone}>
    <div class="h-full" style:min-width="{LAYOUT.live.min}rem">
      <LivePane {connected} {stageBar} pageLink={(path) => workspace.link(`${openHome}/${path}`)}>
        {#snippet start(diagnostics)}
          <div class="app-bar w-rail shrink-0 justify-center border-r px-1.5">
            <LogoMenu
              station={{
                show: { label: 'Show workspace', icon: LayoutDashboard, ...workspace.link() },
                settings: workspace.link(`${home}/settings`),
                docked: false,
                onDock: (docked) => docked && window.close(),
                stageBar,
                diagnostics
              }}
            />
          </div>
          <Breadcrumb.Root class="flex min-w-0 self-stretch">
            <Breadcrumb.List class="gap-0 text-base">
              <Breadcrumb.Item class="self-stretch">
                <StationMenu {station} link={(path) => workspace.link(path)} />
              </Breadcrumb.Item>
              {#if open}
                <Breadcrumb.Separator>/</Breadcrumb.Separator>
                <Breadcrumb.Item>
                  <Breadcrumb.Link
                    {...workspace.link(`${openHome}/run`)}
                    class="truncate px-2 font-medium text-fg hover:underline"
                    aria-label="{open}, show in Station"
                    title="Show {open} in Station">{open}</Breadcrumb.Link
                  >
                </Breadcrumb.Item>
              {/if}
              <Breadcrumb.Separator>/</Breadcrumb.Separator>
              <Breadcrumb.Item class="shrink-0">
                <Breadcrumb.Page class="px-1">Live</Breadcrumb.Page>
              </Breadcrumb.Item>
            </Breadcrumb.List>
          </Breadcrumb.Root>
        {/snippet}
      </LivePane>
    </div>
  </div>
{/if}
