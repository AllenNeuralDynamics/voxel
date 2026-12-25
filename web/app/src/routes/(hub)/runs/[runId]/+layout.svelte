<script lang="ts">
  import { untrack } from 'svelte';

  import { ApiError } from '$lib/api/client';
  import { Button } from '@voxel/kit';

  import type { LayoutProps } from './$types';
  import { RunPage, provideRun } from './run.svelte';
  import RunAppBar from './RunAppBar.svelte';

  let { children, params }: LayoutProps = $props();
  const run = provideRun(untrack(() => new RunPage(params.runId)));
  let bar: RunAppBar;
  const error = $derived.by(() => {
    const { error, isFetching } = run.detail;
    if (!error || isFetching) return '';
    if (run.data) return 'Could not refresh run. Showing the last available revision.';
    return error instanceof ApiError && error.status === 404 ? 'Run unavailable' : 'Could not load run';
  });
</script>

<RunAppBar {run} bind:this={bar} />
<div class="flex shrink-0 items-center gap-2 text-sm text-fg-muted" class:p-inset={error || !run.data}>
  <span role="status">{error || (run.detail.isPending ? 'Loading run…' : '')}</span>
  {#if error}
    <Button
      variant="secondary"
      size="sm"
      class="ml-auto"
      onclick={() => {
        bar.focusHeading();
        void run.detail.refetch();
      }}>Retry</Button
    >
  {/if}
</div>
{#if run.data}
  <div class="@container/run min-h-0 flex-1 overflow-hidden">
    {@render children()}
  </div>
{/if}
