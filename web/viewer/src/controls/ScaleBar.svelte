<script lang="ts">
  import { scaleBar } from './scale';

  let { pixelsPerMicron, availableWidth }: { pixelsPerMicron: number; availableWidth: number } = $props();
  const bar = $derived(scaleBar(pixelsPerMicron, availableWidth));
</script>

<div class="scale" style:width={bar.pixels + 'px'}>{bar.label}</div>

<style>
  .scale {
    position: relative;
    pointer-events: none;
    /* Let a long label extend toward the image without stretching the calibrated line. */
    display: grid;
    grid-template-columns: minmax(max-content, 100%);
    text-align: center;
    color: var(--on-image, var(--fg));
    font-size: 0.87rem;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    padding-bottom: 4px;
    border-bottom: 1px solid currentColor;
  }
  .scale::before,
  .scale::after {
    content: '';
    position: absolute;
    bottom: 0;
    height: 5px;
    width: 1px;
    background: currentColor;
  }
  .scale::before {
    left: 0;
  }
  .scale::after {
    right: 0;
  }
</style>
