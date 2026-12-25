<script lang="ts">
  import { Button, NumberBox } from '@voxel/kit';
  import { Check } from '@voxel/kit/icons';

  import { autoBlack, autoWhite, type Image } from '../images';
  import Levels from './Levels.svelte';

  let { image, showPlot = false }: { image: Image; showPlot?: boolean } = $props();
  // The last fitted bin can end one count beyond the brightest sensor value.
  const low = $derived(image.range[0]);
  const high = $derived(Math.min(image.range[1], image.maximum));
  const fitted = $derived(image.settings.window === undefined);
  const levels = $derived(image.autoLevels);
</script>

<div class="min-w-0 shrink-0 text-sm">
  {#if showPlot}
    <div class="mb-2 grid h-[6.5rem] grid-cols-1 border-b border-line-muted px-1.5 pb-1.5">
      <Levels {image} />
    </div>
  {/if}
  <div class="mb-1.5 flex items-center justify-between">
    <span class="font-medium">Histogram range</span>
    <Button
      variant="quiet"
      size="xs"
      aria-pressed={fitted}
      class="gap-1 aria-pressed:bg-element-selected"
      onclick={() => image.setRange()}
    >
      {#if fitted}<Check class="size-3.5" aria-hidden="true" />{/if}
      Fit to data
    </Button>
  </div>
  <div class="grid grid-cols-2 gap-1.5">
    <NumberBox
      value={low}
      min={0}
      max={high - 1}
      step={1}
      prefix="Min"
      aria-label="Min histogram range"
      onChange={(value) => image.setRange([value, high])}
    />
    <NumberBox
      value={high}
      min={low + 1}
      max={image.maximum}
      step={1}
      prefix="Max"
      aria-label="Max histogram range"
      onChange={(value) => image.setRange([low, value])}
    />
  </div>
  <table class="mt-2.5 w-full table-fixed border-t border-line-muted text-fg-muted" aria-label="Auto levels">
    <thead>
      <tr>
        <th scope="col" class="w-[30%] text-left font-medium text-fg">Auto levels</th>
        <th scope="col" class="w-[37%]">Percentile</th>
        <th scope="col">Limit</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <th scope="row">Black</th>
        <td>
          <NumberBox
            class="w-full"
            value={levels.black}
            min={0}
            max={levels.white - 0.001}
            step={0.001}
            decimals={3}
            home={autoBlack}
            suffix="%"
            aria-label="Black percentile"
            onChange={(black) => image.setAutoLevels({ ...levels, black })}
          />
        </td>
        <td>
          <NumberBox
            class="w-full"
            value={levels.floor}
            min={0}
            max={levels.ceiling - 1}
            step={1}
            home={0}
            prefix="≥"
            aria-label="Black floor"
            onChange={(floor) => image.setAutoLevels({ ...levels, floor })}
          />
        </td>
      </tr>
      <tr>
        <th scope="row">White</th>
        <td>
          <NumberBox
            class="w-full"
            value={levels.white}
            min={levels.black + 0.001}
            max={100}
            step={0.001}
            decimals={3}
            home={autoWhite}
            suffix="%"
            aria-label="White percentile"
            onChange={(white) => image.setAutoLevels({ ...levels, white })}
          />
        </td>
        <td>
          <NumberBox
            class="w-full"
            value={levels.ceiling}
            min={levels.floor + 1}
            max={image.maximum}
            step={1}
            home={image.maximum}
            prefix="≤"
            aria-label="White ceiling"
            onChange={(ceiling) => image.setAutoLevels({ ...levels, ceiling })}
          />
        </td>
      </tr>
    </tbody>
  </table>
</div>

<style>
  th,
  td {
    padding-top: 0.45rem;
  }
  th:not(:first-child),
  td {
    padding-left: 0.45rem;
    font-weight: 400;
  }
  thead th {
    padding-top: 0.75rem;
  }
  tbody th {
    text-align: left;
    font-weight: 400;
  }
</style>
