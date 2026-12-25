<script lang="ts">
  import { useSamples } from './directory.svelte';

  const directory = useSamples();
</script>

{#if directory.wide}
  <p role="status" class="grid h-full place-items-center text-sm text-fg-muted">
    {directory.result.isPending ? 'Loading samples…' : 'Select a sample to inspect'}
  </p>
{/if}
