<script lang="ts">
  import { ScrollArea } from '@voxel/kit';

  import * as Overlay from '../../overlay';
  import { useControl } from '../context';
  import ChannelActions from '../controls/ChannelActions.svelte';
  import Levels from '../controls/Levels.svelte';
  import { histogramRanges, stripRanges } from './histogram-ranges';

  let { edge = 'bottom', align = 'center', movable = true, resizable = true, ...item }: Overlay.ItemProps = $props();
  const viewer = useControl('palette');
  const mode = $derived(viewer.plane.display.palette.get());
  const images = $derived(viewer.plane.images);
  const count = $derived(images.length);
  let units = $state<DOMRectReadOnly>();
  const rem = $derived(units?.width || 16);
  const ranges = $derived(
    mode === 'standard' ? histogramRanges(count, rem) : stripRanges(count, rem, units?.height || 32)
  );
</script>

{#if count}
  <div class="units" aria-hidden="true" bind:contentRect={units}></div>
  <Overlay.Item
    id="channels"
    label="channel controls"
    {...item}
    {edge}
    {align}
    {movable}
    resizable={mode === 'standard' && resizable}
    sizeKey={String(count)}
    {ranges}
  >
    {#snippet children({ edge: dock, range })}
      {@const side = Overlay.opposite[dock]}
      {#if mode === 'standard'}
        {@const scrolling = count > range.columns * range.rows}
        <ScrollArea.Root
          type="auto"
          class="frame-overlay"
          viewportProps={{
            'aria-label': 'Channel histograms',
            role: 'region',
            tabindex: scrolling ? 0 : -1,
            class: '@container-size overscroll-contain snap-y snap-mandatory'
          }}
        >
          <ul
            class="channels"
            class:scrolling
            aria-label="Channel levels"
            style:--columns={range.columns}
            style:--rows={range.rows}
          >
            {#each images as image, i (image.channelKey)}
              <li
                class="channel"
                class:muted={image.channel?.muted}
                class:beside={i % range.columns !== 0}
                class:below={i >= range.columns}
                class:wide={range.columns === 2 && count % 2 === 1 && i === count - 1}
              >
                <div class="-mx-1 flex min-w-0 items-center justify-between gap-1">
                  <ChannelActions {image} {side} />
                </div>
                <Levels {image} />
              </li>
            {/each}
          </ul>
        </ScrollArea.Root>
      {:else}
        <ul
          class="compact flex min-w-0 items-stretch overflow-auto frame-overlay p-0.5"
          class:vertical={range.rows > 1}
          aria-label="Channels"
        >
          {#each images as image (image.channelKey)}
            <li class="flex min-w-0 items-center justify-between gap-1 px-1" class:muted={image.channel?.muted}>
              <ChannelActions {image} {side} compact />
            </li>
          {/each}
        </ul>
      {/if}
    {/snippet}
  </Overlay.Item>
{/if}

<style>
  .units {
    position: absolute;
    width: 1rem;
    height: calc(var(--ui-xs) + 0.75rem);
    visibility: hidden;
  }
  .compact.vertical {
    flex-direction: column;
  }
  .compact:not(.vertical) li {
    flex: 1 0 7rem;
  }
  .compact:not(.vertical) li + li {
    border-inline-start: 1px solid var(--line-muted);
  }
  .vertical li {
    flex: 1 0 var(--ui-xs);
  }
  .vertical li + li {
    border-top: 1px solid var(--line-muted);
  }
  .channels {
    display: grid;
    grid-template-columns: repeat(var(--columns), minmax(0, 1fr));
    grid-auto-rows: calc(100cqh / var(--rows));
  }
  .scrolling {
    padding-inline-end: 0.5rem;
  }
  .channel {
    min-width: 0;
    padding: 0.35rem 0.7rem;
    display: grid;
    gap: 0.35rem;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: var(--ui-xs) minmax(0, 1fr);
    scroll-snap-align: start;
  }
  .beside {
    border-inline-start: 1px solid var(--line-muted);
  }
  .below {
    border-top: 1px solid var(--line-muted);
  }
  .wide {
    grid-column: 1 / -1;
  }
  .muted {
    opacity: 0.5;
  }
</style>
