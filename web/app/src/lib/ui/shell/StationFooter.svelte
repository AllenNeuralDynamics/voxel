<script lang="ts">
  import type { Snippet } from 'svelte';

  import StageBar from '$lib/ui/spatial/StageBar.svelte';
  import { Button } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { Square } from '@voxel/kit/icons';

  import { useStation } from './context';
  import type { StageBarSettings } from './layout';
  import StatusBar from './StatusBar.svelte';

  let { stageBar, lasers, children }: { stageBar?: StageBarSettings; lasers: boolean; children: Snippet } = $props();

  const station = useStation();
  const session = $derived(station.session);
  const stage = $derived(session?.stage);

  function halt() {
    // Do not wait for another axis or for a moving flag from the feed.
    for (const request of stage?.halt() ?? []) reportFailure(request, { title: 'Halt stage' });
  }
</script>

<footer class="min-w-0" aria-label={stageBar?.pane === 'station' ? 'Station status' : 'Stream and power'}>
  {#if stageBar?.shown}
    {#key session}
      <StageBar ranges={stageBar.ranges.get()} />
    {/key}
  {/if}
  <!-- Docked Live shares the Station window's connection message. -->
  <StatusBar feed={station.feed} of="station" secondary={!stageBar} {children}>
    {#snippet actions()}
      <div class="ml-auto flex shrink-0 items-center gap-1.5 pr-inset pl-1">
        {#if lasers}
          <Button variant="danger" size="xs" disabled={!session} onclick={() => session?.lasersOff()}>Lasers off</Button
          >
        {/if}
        {#if stageBar}
          <Button
            variant="danger"
            size="xs"
            disabled={!stage?.canHalt}
            title={session && `Halt all stage axes on ${session.instrument.name}`}
            onclick={halt}
          >
            <Square aria-hidden="true" class="size-2.5 fill-current" />
            Halt stage
          </Button>
        {/if}
      </div>
    {/snippet}
  </StatusBar>
</footer>
