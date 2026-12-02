<script lang="ts">
  import type { Snippet } from 'svelte';

  /** The page title, kept under the top bar while the page scrolls. */
  let { title, trailing }: { title: string; trailing?: Snippet } = $props();
</script>

<header
  class="sticky top-(--docs-top) z-10 flex min-h-(--docs-title-height) min-w-0 items-end gap-3 bg-shell pt-2 pb-4"
>
  <h1
    class="line-clamp-2 min-w-0 flex-1 text-(length:--docs-title) leading-[1.15] font-light tracking-tight text-balance"
  >
    {title}
  </h1>
  {#if trailing}
    <div class="ml-auto flex shrink-0 items-center gap-2 whitespace-nowrap">{@render trailing()}</div>
  {/if}
</header>
