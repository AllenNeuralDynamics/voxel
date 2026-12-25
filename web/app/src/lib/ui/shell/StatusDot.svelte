<script lang="ts" module>
  import type { StationStatus } from '$lib/api/generated';

  /** The dot of a station or an instrument, and the word for it, which the row's name must also say. */
  export interface DotState {
    tone: 'ok' | 'run' | 'warn' | 'bad' | 'off' | 'closed' | 'none';
    word: string;
  }

  /** What a station does now: offline, faulted, opening or closing, running an acquisition, open, or nothing open. */
  export function stationDot(
    online: boolean,
    status: StationStatus | null | undefined,
    activities: readonly string[]
  ): DotState {
    if (!online) return { tone: 'off', word: 'Offline' };
    if (status === 'faulted') return { tone: 'bad', word: 'Faulted' };
    if (status === 'opening') return { tone: 'run', word: 'Opening' };
    if (status === 'closing') return { tone: 'run', word: 'Closing' };
    if (activities.includes('acquisition')) return { tone: 'run', word: 'Acquisition running' };
    if (status === 'active') return { tone: 'ok', word: 'Open' };
    return { tone: 'none', word: 'No open instrument' };
  }
</script>

<script lang="ts">
  import { cn } from '@voxel/kit/cn';

  // A dot at the right edge of a menu row. It is decorative: the row's accessible name carries its word.
  let { tone, word, class: className }: DotState & { class?: string } = $props();
</script>

<span
  class={cn(
    'size-1.5 shrink-0 translate-y-px rounded-full', // level with the middle of lowercase letters
    {
      ok: 'bg-success-fg',
      run: 'animate-pulse bg-success-fg motion-reduce:animate-none',
      warn: 'bg-warning-fg',
      bad: 'bg-danger-fg',
      off: 'bg-fg-faint',
      closed: 'border border-fg-muted',
      none: 'bg-transparent'
    }[tone],
    className
  )}
  title={word}
  aria-hidden="true"
></span>
