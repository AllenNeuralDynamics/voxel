<script lang="ts">
  import { untrack } from 'svelte';

  import { page } from '$app/state';
  import { getVoxelStation } from '$lib/context.svelte';
  import type { LogEntry } from '$lib/core/types';
  import LogFilters, { LogFilter } from '$lib/ui/LogFilters.svelte';
  import LogLine from '$lib/ui/LogLine.svelte';
  import { Button } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';

  const station = getVoxelStation();
  const id = $derived(page.params.acquisitionId ?? '');
  let lines = $state<LogEntry[]>([]);
  let moreLines = $state<number | null>(null);
  const logFilter = new LogFilter();
  $effect(() => {
    void id;
    lines = [];
    moreLines = 0;
    untrack(() => reportFailure(loadLines()));
  });

  async function loadLines(): Promise<void> {
    const asked = id;
    const found = await station.loadAcquisitionLog(asked, lines.at(-1)?.seq ?? 0);
    if (asked !== id) return;
    lines = [...lines, ...found.items];
    moreLines = found.next_after_seq;
  }
</script>

<!-- Search and filters find lines among those loaded; "Show more" loads the next page. -->
<div class="overflow-hidden frame-tinted text-sm">
  <!-- A kit section header's height and side padding; the boxes wrap on a narrow page. -->
  <div class="flex min-h-10 flex-wrap items-center gap-1 border-b border-line-faint px-2.5 py-1">
    <LogFilters filter={logFilter} {lines} />
  </div>
  <ol class="py-2 font-mono">
    {#each logFilter.shown(lines) as line (line.seq)}
      <LogLine {line} wrap class="px-3" />
    {:else}
      <li class="px-3 font-sans text-fg-muted">{lines.length ? 'No lines match' : 'No log lines'}</li>
    {/each}
  </ol>
</div>
{#if moreLines}
  <Button variant="secondary" size="sm" class="self-start" onclick={() => reportFailure(loadLines())}>Show more</Button>
{/if}
