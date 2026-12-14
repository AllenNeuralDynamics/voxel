<script lang="ts" module>
  import type { LogEntry } from '$lib/core/types';

  import { Prefs } from './prefs';

  // A level shows its lines and those of every level above it, as a Python logger's level does.
  const LEVELS = { 10: 'Debug', 20: 'Info', 30: 'Warning', 40: 'Error' } as const;

  /** What a log list shows: 1 source or all, the lowest level (kept for the browser, as the Diagnostics log has it),
   * and words to find in a line's message or source. */
  export class LogFilter {
    source = $state('');
    words = $state('');

    shown(lines: LogEntry[]): LogEntry[] {
      const words = this.words.trim().toLowerCase();
      const lowest = Prefs.logLevel.get();
      return lines.filter(
        (line) =>
          line.level >= lowest &&
          (!this.source || line.logger === this.source) &&
          (!words || line.message.toLowerCase().includes(words) || line.logger.toLowerCase().includes(words))
      );
    }
  }
</script>

<script lang="ts">
  import { Select, TextBox } from '@voxel/kit';

  interface Props {
    filter: LogFilter;
    /** The lines it picks from, for its list of sources. */
    lines: LogEntry[];
  }

  let { filter, lines }: Props = $props();

  const sources = $derived([...new Set(lines.map((line) => line.logger))].sort());
</script>

<!-- Boxes like the search box, which sits at the right. -->
<Select
  size="xs"
  class="flex-[0_0_8rem]"
  aria-label="Lowest level"
  value={Prefs.logLevel.get()}
  options={[10, 20, 30, 40] as const}
  prefix="Level"
  formatLabel={(level) => LEVELS[level]}
  onChange={Prefs.logLevel.set}
/>
<Select
  size="xs"
  class="min-w-0 flex-[0_1_10rem]"
  aria-label="Source"
  value={filter.source}
  options={['', ...sources]}
  formatLabel={(source) => source || 'All sources'}
  onChange={(source) => (filter.source = source)}
/>
<TextBox
  size="xs"
  class="ml-auto min-w-24 flex-[0_1_13rem]"
  live
  placeholder="Search"
  aria-label="Search the log"
  value={filter.words}
  onChange={(text) => (filter.words = text)}
/>
