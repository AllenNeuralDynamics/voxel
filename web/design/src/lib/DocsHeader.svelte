<script lang="ts">
  import type { Snippet } from 'svelte';

  /** The page title, kept under the top bar while the page scrolls. */
  let { title, trailing }: { title: string; trailing?: Snippet } = $props();
</script>

<header class="h-pane-header sticky top-app-bar z-10 flex min-w-0 items-center gap-3 bg-shell">
  <h1 class="min-w-0 flex-1 truncate text-xl font-normal">{title}</h1>
  {#if trailing}
    <div class="ml-auto flex shrink-0 items-center gap-2 whitespace-nowrap">{@render trailing()}</div>
  {/if}
</header>
