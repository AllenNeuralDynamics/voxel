<script lang="ts">
  import { type Snippet, untrack } from 'svelte';

  import { Prefs } from '$lib/ui/prefs';
  import AppBar from '$lib/ui/shell/app-bar/AppBar.svelte';
  import { streamError } from '$lib/ui/shell/connection';
  import { useStation } from '$lib/ui/shell/context';
  import { LAYOUT, type StageBarSettings } from '$lib/ui/shell/layout';
  import StationFooter from '$lib/ui/shell/StationFooter.svelte';
  import { useShortcut } from '$lib/ui/shortcuts';
  import CoordinateMenuItem from '$lib/ui/spatial/CoordinateMenuItem.svelte';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { ContextMenu } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { wavelengthToColor } from '@voxel/kit/colors';
  import { ChevronUp } from '@voxel/kit/icons';
  import { AutoSplit, createPaneSize, Pane, PaneDivider, PaneGroup, SplitView } from '@voxel/kit/pane';
  import { Live } from '@voxel/viewer';

  import StreamPane from './area/StreamPane.svelte';
  import type { PageLink } from './live-dock.svelte';
  import LiveActions from './LiveActions.svelte';
  import LiveControls from './LiveControls.svelte';
  import PowerPane from './PowerPane.svelte';

  /** The live image and controls, shown in the workspace side pane or the Live window. */
  let {
    start: barStart,
    connected,
    pageLink,
    stageBar
  }: {
    start: Snippet<[{ open: boolean; toggle: () => void }]>;
    connected: boolean;
    /** The workspace and the Live window reach a device page differently. */
    pageLink: PageLink;
    /** Only a detached Live window has its own stage bar and diagnostics shortcut. */
    stageBar?: StageBarSettings;
  } = $props();

  let controls = $state<Snippet>();

  let columnEl = $state<HTMLElement | null>(null);
  let dockRef = $state<Pane>();
  const dockSize = createPaneSize(() => columnEl, {
    collapsed: 0,
    min: LAYOUT.dock.min,
    default: LAYOUT.dock.start,
    fallback: { collapsed: 0, min: 15, default: 30 },
    persist: 'live-footer',
    startCollapsed: true
  });
  const mainSize = createPaneSize(() => columnEl, {
    get min() {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      return (columnEl?.getBoundingClientRect().height ?? 0) / rem / 2;
    },
    fallback: { min: 50 }
  });
  const dockOpen = $derived(dockRef ? !dockRef.isCollapsed() : false);

  const station = useStation();
  const session = $derived(station.session);
  const imaging = $derived(session?.areaImaging);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  // Swapping the split panes remounts the canvas. Keep the view and stream here.
  const planes = $derived(imaging && Live.createPlanes(imaging, { persist: Prefs.liveView.id }));
  $effect(() => imaging?.subscribe());

  const cameras = $derived.by(() => {
    if (!imaging) return [];
    return [...imaging.channels].map(([id, { device }]) => ({
      id,
      color: imaging.images.get(id).stops.at(-1),
      stream: device.streamInfo
    }));
  });
  const streaming = $derived(cameras.filter((camera) => camera.stream).length);
  const dropping = $derived(cameras.filter((camera) => (camera.stream?.dropped_frames ?? 0) > 0).length);

  const lit = $derived((session?.beams ?? []).filter((beam) => beam.source.isOn));

  function toggleDock(): void {
    if (dockRef) dockSize.toggle(dockRef);
  }

  if (untrack(() => stageBar)) useShortcut('diagnostics', toggleDock);
</script>

<div class="grid h-full min-w-0 grid-rows-[auto_minmax(0,1fr)_auto] bg-pane">
  <AppBar class="pl-0">
    {#snippet start()}{@render barStart({ open: dockOpen, toggle: toggleDock })}{/snippet}
    {#snippet end()}
      {@render controls?.()}
      <LiveActions />
    {/snippet}
  </AppBar>
  <PaneGroup direction="vertical" bind:ref={columnEl} class="min-h-0">
    <Pane class="min-h-0" {...mainSize}>
      <SplitView
        class="min-h-0"
        panes={{
          image: { horizontal: { min: 30 }, vertical: { min: 15 } },
          settings: { horizontal: { min: 32, default: 32, max: 48 }, vertical: { min: 12 } }
        }}
        persist="live-profile"
        bind:controls
      >
        {#snippet image()}
          <div class="relative h-full bg-image [container:live-area/size]" inert={!connected}>
            {#if imaging && planes}
              <div class="planes">
                {#each planes.current as plane (plane)}
                  <Live.Viewer {plane}>
                    <Live.Overlay.Default coordinates={unit} />

                    {#snippet menu(target)}
                      <Live.Controls.Menu {target}>
                        {#if target.position}
                          {@const { x, y, z } = target.position}
                          <CoordinateMenuItem position={[x, y, z]} {unit} />
                          <ContextMenu.Separator />
                        {/if}
                      </Live.Controls.Menu>
                    {/snippet}
                  </Live.Viewer>
                {:else}
                  <div class="grid place-items-center text-sm text-on-image-muted">
                    No camera planes in this profile
                  </div>
                {/each}
              </div>
              <div
                class="pointer-events-none absolute inset-0 grid place-items-center p-4 text-center text-sm text-on-image-muted"
                role="status"
              >
                {streamError(imaging.error) ?? ''}
              </div>
            {:else if session}
              <div class="grid h-full place-items-center text-sm text-on-image-muted">No area cameras</div>
            {/if}
          </div>
        {/snippet}
        {#snippet settings()}
          <section class="h-full" aria-label="Live controls" inert={!connected}>
            <LiveControls {pageLink} />
          </section>
        {/snippet}
      </SplitView>
    </Pane>
    <PaneDivider ondblclick={toggleDock} />
    <Pane bind:this={dockRef} {...dockSize} collapsible class="min-h-0 bg-pane">
      <!-- Side by side when they fit, so each sits over its summary in the bar. -->
      <AutoSplit
        persist="live-dock"
        panes={{
          stream: { horizontal: { min: 28 }, vertical: { min: 5 } },
          power: { horizontal: { min: 18, default: 30, max: 40 }, vertical: { min: 5, default: 8 } }
        }}
      >
        {#snippet stream()}<StreamPane {imaging} {pageLink} />{/snippet}
        {#snippet power()}<PowerPane {pageLink} />{/snippet}
      </AutoSplit>
    </Pane>
  </PaneGroup>
  <StationFooter {stageBar} lasers>
    <button
      type="button"
      class={cn(
        'relative flex h-full min-w-0 flex-1 cursor-pointer items-center gap-2 pr-0.5 pl-inset text-sm hover:bg-tint',
        dockOpen && 'bg-tint'
      )}
      aria-expanded={dockOpen}
      onclick={toggleDock}
    >
      <span class="flex min-w-0 flex-1 items-center gap-2 overflow-hidden whitespace-nowrap tabular-nums">
        {#each cameras as camera (camera.id)}
          {@const dropped = camera.stream?.dropped_frames ?? 0}
          {@const label = camera.stream
            ? `${camera.id}: ${camera.stream.frame_rate_fps.toFixed(1)} fps, ${dropped} dropped`
            : `${camera.id}: idle`}
          <!-- Filled: it streams. Ring: idle. The warning color: it drops frames. -->
          <span
            class="size-2 rounded-[1px] border"
            style:border-color={dropped > 0 ? 'var(--warning-fg)' : camera.color}
            style:background-color={camera.stream ? (dropped > 0 ? 'var(--warning-fg)' : camera.color) : 'transparent'}
            title={label}
            role="img"
            aria-label={label}
          ></span>
        {/each}
        {#if cameras.length > 0}
          {#if dropping > 0}
            <span class="truncate text-warning-fg">{dropping} dropping</span>
          {:else}
            <span class={cn('truncate', streaming === 0 && 'text-fg-faint')}
              >{streaming === 0 ? 'Idle' : `${streaming} streaming`}</span
            >
          {/if}
        {/if}
      </span>
      <span class="flex min-w-0 items-center gap-1.5 whitespace-nowrap">
        {#each lit as beam (beam.source.id)}
          {@const color = wavelengthToColor(beam.source.wavelength)}
          <!-- Faint: laser on, but its light is blocked downstream. -->
          <span
            class="size-2.5 shrink-0 rounded-full border-2"
            style:border-color={color}
            style:background-color={beam.reaches ? color : `color-mix(in oklab, ${color} 30%, transparent)`}
            aria-hidden="true"
          ></span>
        {/each}
        {#if session}
          <span class={cn(lit.length === 0 && 'text-fg-faint')}
            >{lit.length === 0 ? 'All off' : `${lit.filter((beam) => beam.reaches).length} on`}</span
          >
        {/if}
      </span>
      <span class="sr-only">Stream and power</span>
      <ChevronUp class={cn('size-3 shrink-0 text-fg-muted', dockOpen && 'rotate-180')} aria-hidden="true" />
    </button>
  </StationFooter>
</div>

<style>
  .planes {
    display: grid;
    height: 100%;
    grid-auto-rows: minmax(0, 1fr);
    gap: 1px;
  }
  @container live-area (aspect-ratio > 1.6) {
    .planes {
      grid-auto-flow: column;
      grid-auto-columns: minmax(0, 1fr);
    }
  }
</style>
