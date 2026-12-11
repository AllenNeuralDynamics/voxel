<script lang="ts">
  import type { Snippet } from 'svelte';

  import { VoxelLogo } from '@voxel/kit';

  // A page outside any station, such as the station list or an error: the app's bar, then 1 left-aligned column.
  let { label, heading, children }: { label?: string; heading: string; children?: Snippet } = $props();
</script>

<div class="flex min-h-dvh flex-col bg-canvas text-fg">
  <header class="flex h-12 shrink-0 items-center border-b border-line px-8">
    <a
      class="flex shrink-0 items-center gap-2.5 rounded-md text-xl font-semibold focus-visible:outline-2 focus-visible:outline-focus"
      href="/"
    >
      <VoxelLogo class="size-7 shrink-0" /><span>Voxel <span class="font-normal text-fg-muted">Station</span></span>
    </a>
  </header>
  <main class="w-full max-w-lg px-8 pt-6 pb-8">
    {#if label}<p class="font-mono text-sm text-fg-faint">{label}</p>{/if}
    <h1 class="mt-1 mb-6 text-2xl font-medium">{heading}</h1>
    {@render children?.()}
  </main>
</div>
