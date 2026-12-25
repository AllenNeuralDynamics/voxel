<script lang="ts">
  import RunAppBar from './[runId]/RunAppBar.svelte';
  import { useRuns } from './runs.svelte';

  const runs = useRuns();
</script>

{#if runs.wide}
  <RunAppBar />
  <p role="status" class="grid h-full place-items-center text-sm text-fg-muted">
    {runs.result.isPending ? 'Loading runs…' : 'Select a run to inspect'}
  </p>
{/if}
