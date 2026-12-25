<script lang="ts">
  import { Popover } from '@voxel/kit';
  import { ChevronRight } from '@voxel/kit/icons';

  import type { Edge } from '../../overlay';
  import type { Image } from '../images';
  import ColormapPicker from './ColormapPicker.svelte';
  import HistogramSettings from './HistogramSettings.svelte';

  let { image, side, compact = false }: { image: Image; side: Edge; compact?: boolean } = $props();
  const library = $derived(image.channel?.colormaps);
</script>

{#snippet caption()}
  {#if compact}
    <span
      class="h-2.5 w-6 shrink-0 rounded-xs ring-1 ring-line-faint"
      style:background={'linear-gradient(to right, ' + image.stops.join(',') + ')'}
    ></span>
  {/if}
  <span class="truncate">{image.label}</span>
{/snippet}

{#if library}
  <Popover.Root>
    <Popover.Trigger
      class="flex h-ui-xs min-w-0 items-center gap-1.5 rounded-sm px-1 text-sm font-medium text-fg hover:bg-element-hover aria-expanded:bg-element-selected"
      aria-label="{image.label} colormap, {image.id}"
      title="{image.label} — {image.colormap ? library.name(image.colormap) : 'Automatic'}"
    >
      {@render caption()}
    </Popover.Trigger>
    <Popover.Content
      {side}
      align="start"
      sideOffset={8}
      aria-label="{image.label} colormap"
      class="flex max-h-(--bits-popover-content-available-height) w-[min(22rem,95vw)] flex-col overflow-y-auto frame-overlay! p-2.5 data-[state=closed]:pointer-events-none"
    >
      <ColormapPicker {image} />
    </Popover.Content>
  </Popover.Root>
{:else}
  <span class="flex min-w-0 items-center gap-1.5 px-1 text-sm font-medium text-fg">{@render caption()}</span>
{/if}

<Popover.Root>
  <Popover.Trigger
    aria-label="{image.label} histogram settings, {image.id}"
    title="Histogram settings"
    class="grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted hover:bg-element-hover hover:text-fg aria-expanded:bg-element-selected aria-expanded:text-fg"
  >
    <ChevronRight class="size-3.5" aria-hidden="true" />
  </Popover.Trigger>
  <Popover.Content
    {side}
    align="end"
    sideOffset={8}
    aria-label="{image.label} histogram settings"
    class="max-h-(--bits-popover-content-available-height) w-[min(22rem,95vw)] overflow-y-auto frame-overlay! p-2.5 data-[state=closed]:pointer-events-none"
  >
    <HistogramSettings {image} showPlot={compact} />
  </Popover.Content>
</Popover.Root>
