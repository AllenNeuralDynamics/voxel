<script lang="ts">
  import type { Image } from '../images';
  import ColormapPicker from './ColormapPicker.svelte';
  import HistogramSettings from './HistogramSettings.svelte';

  /** Full channel editor for controls outside a viewer, including before the first frame. */
  let { image }: { image: Image } = $props();
</script>

<HistogramSettings {image} showPlot />
{#if image.channel?.colormaps}
  <div class="mt-2.5 flex min-h-0 flex-col border-t border-line-muted pt-2.5">
    <ColormapPicker {image} />
  </div>
{/if}
