<script lang="ts">
  import type { ComponentProps } from 'svelte';

  import Coordinates from '../../controls/Coordinates.svelte';
  import * as Overlay from '../../overlay';
  import { useFeature } from '../controls/display.svelte';

  let {
    unit,
    edge = 'bottom',
    align = 'center',
    ...item
  }: Overlay.IntrinsicItemProps & { unit?: ComponentProps<typeof Coordinates>['unit'] } = $props();

  const viewer = useFeature('coordinates');
  const cursor = $derived(viewer.view.display.coordinates ? viewer.cursor : undefined);
  const position = $derived(cursor?.plane?.coordinates ?? cursor?.hit?.position);
  const reading = $derived(position && { axes: cursor?.plane?.axes ?? ['X', 'Y', 'Z'], position });

  // Keep the same footprint when the pointer leaves the canvas to reach the grip.
  let last = $state.raw<typeof reading>();
  $effect(() => {
    if (item.movable && reading) last = reading;
  });
  const content = $derived(reading ?? (item.movable && viewer.view.display.coordinates ? last : undefined));
</script>

<Overlay.Item id="coordinates" label="coordinates" {edge} {align} {...item}>
  {#if content}
    <div
      class="pointer-events-none"
      class:invisible={!position}
      class:with-scale={viewer.view.display.scale && viewer.controls.mounted.has('scale')}
      class:outlines={viewer.fallback}
    >
      <Coordinates {...content} {unit} />
    </div>
  {/if}
</Overlay.Item>

<style>
  div {
    padding-bottom: 4px;
  }
  .outlines {
    padding-bottom: 2rem;
  }
  @container (width < 36rem) {
    .with-scale:not(.outlines) {
      padding-bottom: 0;
    }
  }
</style>
