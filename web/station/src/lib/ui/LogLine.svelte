<script lang="ts">
  import type { LogEntry } from '$lib/core/types';
  import { time } from '$lib/ui/time';
  import { cn } from '@voxel/kit/cn';
  import { describeChain } from '@voxel/kit/failures';

  interface Props {
    line: LogEntry;
    /** Wrap a long message. Else it is cut to 1 line, and the whole message is its title. */
    wrap: boolean;
    class?: string;
  }

  let { line, wrap, class: className }: Props = $props();
  const colorOf = (level: number): string =>
    level >= 40 ? 'text-danger-fg' : level >= 30 ? 'text-warning-fg' : level >= 20 ? 'text-fg' : 'text-fg-faint';
</script>

<!--
  1 line of a log, as an item of an ol: its time, message and logger in 3 columns. The error logged with the line
  shows under its message, and opens to its traceback.
-->
<li class={cn('grid grid-cols-[5rem_minmax(0,1fr)_auto] gap-x-3 hover:bg-tint', wrap && 'items-start', className)}>
  <time class="text-fg-faint" datetime={line.emitted_at}>{time(new Date(line.emitted_at))}</time>
  <span
    class={cn(wrap ? 'wrap-break-word whitespace-pre-wrap' : 'truncate', colorOf(line.level))}
    title={wrap ? undefined : line.message}>{line.message}</span
  >
  <span class="max-w-48 truncate text-fg-faint">{line.logger}</span>
  {#if line.cause.length > 0}
    <details class="col-span-2 col-start-2 pb-1">
      <summary class={cn('cursor-pointer', colorOf(line.level))}>{describeChain(line.cause)}</summary>
      {#if line.detail}<pre class="overflow-x-auto text-fg-muted">{line.detail}</pre>{/if}
    </details>
  {/if}
</li>
