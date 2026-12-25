<script lang="ts">
  import type { Snippet } from 'svelte';
  import type { ClassValue } from 'svelte/elements';

  import { useFeature } from './display.svelte';

  useFeature('group');
  let { label, children, class: className }: { label: string; children: Snippet; class?: ClassValue } = $props();
</script>

<div role="group" aria-label={label} data-scene-group class={['frame-overlay', className]}>
  {@render children()}
</div>

<style>
  [data-scene-group] {
    /* Match the inset and control height of a medium kit RadioBar. */
    --action: calc(var(--ui-md) - var(--spacing));
    position: relative;
    display: flex;
    flex: none;
    width: fit-content;
    align-items: center;
    gap: 2px;
    height: var(--ui-md);
    padding: calc(var(--spacing) / 2);
    pointer-events: auto;
  }
  [data-scene-group]:has(:global([aria-expanded='true'])) {
    /* Keep the open panel above interactive markers on the canvas. */
    z-index: 20;
  }
</style>
