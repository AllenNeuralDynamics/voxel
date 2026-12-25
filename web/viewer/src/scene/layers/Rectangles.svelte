<script lang="ts" generics="T">
  import { read, type Box, type Rect } from '../geometry';
  import Boxes from './boxes/Boxes.svelte';
  import type { BoxProps } from './boxes/layer';

  let { data, geometry, highlighted = $bindable(), ...options }: BoxProps<T, Rect> = $props();

  // A single exposure and a detector footprint share the flat-box draw and hit paths.
  function flatBox(item: T, index: number): Box {
    const { center, edges } = read(geometry, item, index) ?? (item as Rect);
    return { center, edges: [[0, 0, 0], ...edges] };
  }
</script>

<Boxes {...options} {data} geometry={flatBox} bind:highlighted />
