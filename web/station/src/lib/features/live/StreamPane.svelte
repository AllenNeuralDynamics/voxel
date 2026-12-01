<script lang="ts">
  import { prefersReducedMotion } from 'svelte/motion';

  import { getChannelPrefs, getLiveView, getVoxelStation } from '$lib/context.svelte';
  import { AreaCamera } from '$lib/core/device.svelte';
  import type { StreamInfo } from '$lib/core/types';
  import { FRAME_HISTORY_MS, frameRate } from '$lib/features/live-view/arrivals';
  import type { LiveLayer, LiveSourceHeader } from '$lib/features/live-view/protocol';
  import { Prefs } from '$lib/ui/prefs';
  import { Button, Select } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { Pause, Play } from '@voxel/kit/icons';

  import type { PageLink } from './live-dock.svelte';

  const { pageLink }: { pageLink: PageLink } = $props();
  const station = getVoxelStation();
  const liveView = getLiveView();
  const channelPrefs = getChannelPrefs();
  const cameras = $derived(station.session?.devicesOf(AreaCamera) ?? []);
  const columns =
    'grid grid-cols-[minmax(0,1fr)_4rem_4rem_5rem_5rem] @max-[32rem]/stream:grid-cols-[minmax(0,1fr)_4rem_4.75rem_5rem_4.5rem]';

  const SPANS = [10_000, 30_000, FRAME_HISTORY_MS] as const;
  // A lane is about this many pixels wide, so more ticks would only overlap.
  const TICK_STEPS = 1000;
  const BUFFER_WARNING = 0.8;

  const spanMs = $derived(Prefs.streamSpan.get());
  let pausedAt = $state<string | null>(null);
  let now = $state(performance.now());

  $effect(() => {
    if (pausedAt) return;
    now = performance.now();
    if (prefersReducedMotion.current) {
      const timer = setInterval(() => (now = performance.now()), 1000);
      return () => clearInterval(timer);
    }
    let frame = requestAnimationFrame(function tick() {
      now = performance.now();
      frame = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(frame);
  });

  function togglePause(): void {
    pausedAt = pausedAt ? null : new Date().toLocaleTimeString([], { hour12: false });
  }

  const spanLabel = (ms: number): string => (ms >= 60_000 ? `${ms / 60_000} min` : `${ms / 1000} s`);

  /** The part of the buffer that holds frames not yet taken, or null when the camera does not say. */
  function bufferFill(info: StreamInfo | undefined): number | null {
    if (!info || info.input_buffer_size < 0 || info.output_buffer_size < 0) return null;
    const total = info.input_buffer_size + info.output_buffer_size;
    return total > 0 ? info.output_buffer_size / total : null;
  }

  /** 1 tick for each arrival in the span, x from 0 to TICK_STEPS across the lane. */
  function ticks(times: readonly number[]): string {
    const start = now - spanMs;
    let path = '';
    let previous = -1;
    for (const at of times) {
      if (at < start) continue;
      const x = Math.round(((at - start) / spanMs) * TICK_STEPS);
      if (x === previous) continue;
      previous = x;
      path += `M${x} 1V0`;
    }
    return path;
  }

  /** The times the page was hidden within the span, as x ranges across the lane. */
  const hiddenBands = $derived.by(() => {
    const start = now - spanMs;
    return liveView.arrivals.hidden
      .map(([from, to]) => [Math.max(from, start), to ?? now] as const)
      .filter(([from, to]) => to > start && to > from)
      .map(([from, to]) => ({ x: ((from - start) / spanMs) * TICK_STEPS, w: ((to - from) / spanMs) * TICK_STEPS }));
  });

  /** Whether a camera shows its lanes: it takes part in the running activity, or frames arrived within the span. When
   * unsure it stays open, so a stalled camera keeps its empty lanes. */
  function isOpen(camera: string): boolean {
    if (liveView.streams(camera)) return true;
    const recent = (layer: LiveLayer): boolean =>
      (liveView.arrivals.of(camera, layer).at(-1) ?? -Infinity) >= now - spanMs;
    return recent('overview') || recent('viewport');
  }

  const openCount = $derived(cameras.filter((camera) => isOpen(camera.id)).length);
  // Open cameras first, then the folded ones, each group in the rig's order.
  const sorted = $derived([
    ...cameras.filter((camera) => isOpen(camera.id)),
    ...cameras.filter((camera) => !isOpen(camera.id))
  ]);

  /** Why the page gets no frames from a camera that sent some: "Hidden" when the page was hidden since, else
   * "Stopped". Null while frames flow, or before the first one. */
  function stopped(camera: string): 'Hidden' | 'Stopped' | null {
    const times = liveView.arrivals.of(camera, 'overview');
    if (times.length === 0 || frameRate(times, now) !== 'stopped') return null;
    return liveView.arrivals.hiddenSince(times.at(-1)) ? 'Hidden' : 'Stopped';
  }

  function color(camera: string): string | undefined {
    const channel = liveView.channels.get(camera);
    const profile = liveView.profileId;
    return channel && profile ? channelPrefs.color(profile, channel, camera) : undefined;
  }

  /** The newest frame's header of a camera layer; reading `frames` redraws the pane as frames arrive. */
  function header(camera: string, layer: LiveLayer): LiveSourceHeader | undefined {
    void liveView.frames;
    return liveView.renderer.header(camera, layer);
  }

  function sizes(header: LiveSourceHeader): string {
    return `${header.source_rect_px.width} × ${header.source_rect_px.height} → ${header.width} × ${header.height}`;
  }

  /** A part of the camera image, from 0 to 1. */
  function part(header: LiveSourceHeader): { x: number; y: number; w: number; h: number } {
    const rect = header.source_rect_px;
    return {
      x: rect.x / header.sensor_width,
      y: rect.y / header.sensor_height,
      w: rect.width / header.sensor_width,
      h: rect.height / header.sensor_height
    };
  }
</script>

{#snippet lane(times: readonly number[], tint: string | undefined)}
  <svg
    class="block w-full overflow-visible"
    style:height="var(--lane-h)"
    viewBox="0 0 {TICK_STEPS} 1"
    preserveAspectRatio="none"
    style:color={tint}
    aria-hidden="true"
  >
    <defs>
      <pattern id="stream-hidden" width="8" height="1" patternUnits="userSpaceOnUse">
        <rect width="4" height="1" class="fill-line-faint" />
      </pattern>
    </defs>
    <rect width={TICK_STEPS} height="1" class="fill-tint" />
    {#each hiddenBands as band, index (index)}
      <rect x={band.x} width={band.w} height="1" fill="url(#stream-hidden)" />
    {/each}

    <path d={ticks(times)} stroke="currentColor" vector-effect="non-scaling-stroke" />
  </svg>
{/snippet}

{#snippet imageMap(
  overview: LiveSourceHeader | undefined,
  detail: LiveSourceHeader | undefined,
  tint: string | undefined
)}
  {@const aspect = overview ? overview.sensor_width / overview.sensor_height : 1}
  <svg
    class="block h-3.5 max-w-5 shrink-0"
    style:width="{0.875 * aspect}rem"
    style:color={tint}
    viewBox="0 0 {100 * aspect} 100"
    aria-hidden="true"
  >
    <rect
      width={100 * aspect}
      height="100"
      class="stroke-line"
      fill="currentColor"
      fill-opacity={overview ? 0.15 : 0}
      vector-effect="non-scaling-stroke"
    />
    {#if detail}
      {@const box = part(detail)}
      <rect
        x={box.x * 100 * aspect}
        y={box.y * 100}
        width={box.w * 100 * aspect}
        height={box.h * 100}
        fill="currentColor"
        stroke="currentColor"
        stroke-width="2"
        vector-effect="non-scaling-stroke"
      />
    {/if}
  </svg>
{/snippet}

<section class="@container/stream flex h-full min-h-0 flex-col" aria-label="Stream">
  <div
    class={[
      columns,
      'px-inset mt-1.5 mb-1 h-ui-md shrink-0 items-center gap-x-2 text-sm @max-[32rem]/stream:flex @max-[32rem]/stream:gap-2'
    ]}
  >
    <div class="flex min-w-0 items-center gap-2">
      <h3 class="font-medium text-fg-muted">Stream</h3>
      <span class="-mr-1.5 w-15 shrink-0">
        <Select
          size="sm"
          variant="plain"
          class="text-sm"
          aria-label="Time span"
          value={spanMs}
          options={[...SPANS]}
          formatLabel={spanLabel}
          onChange={(value) => Prefs.streamSpan.set(value)}
        />
      </span>
      <Button
        variant="quiet"
        size="icon-sm"
        aria-pressed={pausedAt !== null}
        title={pausedAt ? 'Resume' : 'Pause'}
        aria-label={pausedAt ? 'Resume' : 'Pause'}
        onclick={togglePause}
        >{#if pausedAt}<Play class="size-3.5" aria-hidden="true" />{:else}<Pause
            class="size-3.5"
            aria-hidden="true"
          />{/if}</Button
      >
      {#if pausedAt}<span class="truncate text-xs text-fg-faint">{pausedAt}</span>{/if}
    </div>
    <span class="text-right text-fg-faint @max-[32rem]/stream:hidden" aria-hidden="true">fps</span>
    <span class="text-right text-fg-faint @max-[32rem]/stream:hidden" aria-hidden="true">Dropped</span>
    <span class="text-right text-fg-faint @max-[32rem]/stream:hidden" aria-hidden="true">MB/s</span>
    <span class="pr-2.5 text-right text-fg-faint @max-[32rem]/stream:hidden" aria-hidden="true">Buffer</span>
  </div>
  <!-- Each camera gets an equal share of the height, between a floor and a cap; the lanes and the map take the growth. -->
  <div
    class="px-inset @container-size min-h-0 flex-1 overflow-y-auto pb-2"
    style:--rows={Math.max(openCount, 1)}
    style:--folded={cameras.length - openCount}
    style="--row-h: clamp(5.75rem, calc((100cqh - 1.5rem - var(--folded) * 2.6rem) / var(--rows) - 0.375rem), 10rem); --lane-h: clamp(0.75rem, calc((var(--row-h) - 3.75rem) / 3), 1.75rem)"
  >
    <div
      role="table"
      aria-label="Streams"
      class={[
        columns,
        'relative gap-x-2 gap-y-2.5 text-sm whitespace-nowrap tabular-nums @max-[26rem]/stream:flex @max-[26rem]/stream:flex-col'
      ]}
    >
      <div role="row" class="sr-only">
        <span role="columnheader">Camera</span>
        <span role="columnheader">Frame rate</span>
        <span role="columnheader">Dropped</span>
        <span role="columnheader">Data rate</span>
        <span role="columnheader">Buffer</span>
      </div>
      {#each sorted as camera (camera.id)}
        {@const stream = camera.streamInfo}
        {@const fill = bufferFill(stream)}
        {@const tint = color(camera.id)}
        {@const overview = header(camera.id, 'overview')}
        {@const detail = header(camera.id, 'viewport')}
        {@const open = isOpen(camera.id)}
        {@const state = stopped(camera.id)}
        <div
          role="row"
          class={[
            'col-span-5 grid grid-cols-subgrid content-start gap-y-1.5 frame-tinted @max-[26rem]/stream:flex @max-[26rem]/stream:flex-col'
          ]}
        >
          <div
            class="col-span-5 grid grid-cols-subgrid py-1.5 pl-2.5 @max-[26rem]/stream:flex @max-[26rem]/stream:flex-wrap @max-[26rem]/stream:gap-x-3 @max-[26rem]/stream:pr-2.5"
          >
            <span
              role="rowheader"
              class="flex min-w-0 items-center gap-2 @max-[26rem]/stream:basis-full"
              title={displayName(camera.id)}
            >
              <span class="flex w-5 shrink-0 justify-center"
                >{#if overview}{@render imageMap(overview, detail, tint)}{/if}</span
              >
              <a {...pageLink(`devices/${encodeURIComponent(camera.id)}`)} class="truncate hover:underline"
                >{displayName(camera.id)}</a
              >
            </span>
            <span
              role="cell"
              class={['text-right', state === 'Stopped' && 'text-warning-fg', state === 'Hidden' && 'text-fg-muted']}
              >{state ?? (stream ? `${stream.frame_rate_fps.toFixed(1)} fps` : '–')}</span
            >
            <span role="cell" class={['text-right', stream && stream.dropped_frames > 0 && 'text-warning-fg']}>
              {#if stream}{stream.dropped_frames}<span class="hidden @max-[32rem]/stream:inline">&nbsp;dropped</span
                >{:else}–{/if}
            </span>
            <span role="cell" class="text-right">{stream ? `${stream.data_rate_mbs.toFixed(1)} MB/s` : '–'}</span>
            <span role="cell" class="flex items-center justify-end gap-1.5 pr-2.5 @max-[26rem]/stream:pr-0">
              {#if fill === null}
                –
              {:else}
                <span class="h-1.5 w-8 overflow-hidden rounded-full bg-track" aria-hidden="true">
                  <span
                    class={['block h-full', fill >= BUFFER_WARNING ? 'bg-warning-fg' : 'bg-fg-muted']}
                    style:width="{fill * 100}%"
                  ></span>
                </span>
                <span class={fill >= BUFFER_WARNING ? 'text-warning-fg' : undefined}>{Math.round(fill * 100)}%</span>
              {/if}
            </span>
          </div>
          {#if open}
            <dl
              class="col-span-5 grid grid-cols-[4.5rem_auto_minmax(4rem,1fr)] items-center gap-x-2 gap-y-0.5 px-2.5 pb-1.5 @max-[32rem]/stream:grid-cols-[4.5rem_minmax(4rem,1fr)]"
            >
              {#each [['overview', 'Overview', overview], ['viewport', 'Detail', detail]] as const as [layer, label, header] (layer)}
                {@const times = liveView.arrivals.of(camera.id, layer as LiveLayer)}
                <dt class="text-fg-muted" title={header ? sizes(header) : undefined}>{label}</dt>
                <dd
                  class="whitespace-nowrap text-fg-muted @max-[32rem]/stream:hidden"
                  title={header ? sizes(header) : undefined}
                >
                  {#if header}<span class="@max-[44rem]/stream:hidden"
                      >{header.source_rect_px.width} × {header.source_rect_px.height} →
                    </span>{header.width} × {header.height}{:else}{layer === 'viewport' ? 'Not zoomed' : '–'}{/if}
                </dd>
                <dd>{@render lane(times, tint)}</dd>
              {/each}
            </dl>
          {/if}
        </div>
      {/each}
    </div>
  </div>
</section>
