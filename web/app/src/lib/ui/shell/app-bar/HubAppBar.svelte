<script lang="ts">
  import type { Snippet } from 'svelte';

  import StationMenu from '$lib/ui/shell/StationMenu.svelte';

  import type { AppBarContent } from './app-bar.svelte';
  import AppBar from './AppBar.svelte';

  let { content, end, class: className }: { content: AppBarContent; end?: Snippet; class?: string } = $props();
</script>

<AppBar {content} {end} class={className}>
  {#snippet start()}
    <div class="-ml-2 flex min-w-0 items-center self-stretch"><StationMenu /></div>
  {/snippet}
</AppBar>
