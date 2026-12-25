<script lang="ts">
  import { type Snippet, tick } from 'svelte';

  import type { Feed } from '$lib/api/feed/feed.svelte';
  import { Button } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';

  import { describeConnection } from './connection';

  let {
    feed,
    of,
    secondary = false,
    children,
    actions,
    class: className
  }: {
    feed: Feed;
    of: 'station' | 'hub';
    secondary?: boolean;
    children?: Snippet;
    actions?: Snippet<[notice: boolean]>;
    class?: string;
  } = $props();

  const view = $derived(describeConnection(feed, of));
  const notice = $derived(!secondary && view.tone !== 'ok');

  let bar: HTMLDivElement;
  // When Retry disappears, return focus to the restored summary or the rail.
  $effect.pre(() => {
    if (view.tone !== 'ok' || !bar?.querySelector('[data-retry]:focus')) return;
    void tick().then(() => {
      if (document.activeElement !== document.body) return;
      const target = children
        ? bar.querySelector('button')
        : document.querySelector<HTMLButtonElement>('[data-connection-trigger]');
      target?.focus({ preventScroll: true });
    });
  });
</script>

<div
  bind:this={bar}
  class={cn(
    '@container relative status-bar min-w-0',
    notice && 'gap-2 pl-inset',
    className,
    !children && !notice && 'hidden'
  )}
>
  <span
    role="status"
    title={notice ? view.words : undefined}
    class={cn(
      notice ? 'truncate text-sm font-medium' : 'sr-only',
      view.tone === 'retry' ? 'text-warning-fg' : 'text-danger-fg'
    )}>{notice ? view.words : ''}</span
  >
  {#if view.tone === 'ok'}
    {@render children?.()}
  {:else if notice && view.tone === 'off'}
    <Button
      data-retry
      variant="link"
      size="xs"
      class="font-normal text-fg-muted underline underline-offset-2 hover:text-fg"
      onclick={() => feed.retry()}
    >
      Retry
    </Button>
  {/if}
  {@render actions?.(notice)}
</div>
