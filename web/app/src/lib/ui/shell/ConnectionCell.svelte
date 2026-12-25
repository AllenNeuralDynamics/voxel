<script lang="ts">
  import type { Feed } from '$lib/api/feed/feed.svelte';
  import { time } from '$lib/ui/time';
  import { Button, Popover } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { Radio, RadioOff } from '@voxel/kit/icons';

  import { describeConnection } from './connection';

  /**
   * The cell at the foot of the rail: how the tab's feed is. A click opens what it is connected to, since when, and,
   * while it is down, why and a retry. `name` is the station's name; `host` is the computer the feed comes from.
   */
  let { feed, of, name, host }: { feed: Feed; of: 'station' | 'hub'; name?: string; host?: string } = $props();

  const view = $derived(describeConnection(feed, of));
  const TONES = { ok: 'text-fg-muted', retry: 'text-warning-fg', off: 'text-danger-fg' };
</script>

<!-- The bar holds the tint of a feed that is down; the button's hover lies over it. -->
<Popover.Root>
  <div class="status-bar w-rail border-r">
    <Popover.Trigger
      data-connection-trigger
      class={cn(
        'flex size-full cursor-pointer items-center justify-center hover:bg-tint aria-expanded:bg-tint',
        TONES[view.tone]
      )}
      title={view.words}
      aria-label={view.words}
    >
      {#if feed.state === 'connected'}
        <Radio class="size-5 **:stroke-[1.25]" aria-hidden="true" />
      {:else}
        <RadioOff
          class={cn('size-5 **:stroke-[1.25]', view.tone === 'retry' && 'animate-pulse motion-reduce:animate-none')}
          aria-hidden="true"
        />
      {/if}
    </Popover.Trigger>
  </div>
  <Popover.Content side="right" align="end" sideOffset={6} class="flex flex-col gap-2 px-3 py-2.5 text-base">
    <h2 class={cn('font-medium', view.tone !== 'ok' && TONES[view.tone])}>{view.words}</h2>
    <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
      {#if name}
        <dt class="text-fg-muted">Station</dt>
        <dd>{name}</dd>
      {/if}
      {#if host}
        <dt class="text-fg-muted">Computer</dt>
        <dd class="font-mono">{host}</dd>
      {/if}
      <dt class="text-fg-muted">Since</dt>
      <dd class="tabular-nums">{time(new Date(feed.since))}</dd>
    </dl>
    {#if view.why}<p class="text-sm text-fg-muted">{view.why}</p>{/if}
    {#if view.tone === 'off'}
      <Button variant="secondary" class="self-start" onclick={() => feed.retry()}>Retry</Button>
    {/if}
  </Popover.Content>
</Popover.Root>
