<script lang="ts">
  import { LEVEL_ICONS } from '$lib/ui/levels';
  import type { Issue } from '@voxel/kit/failures';

  /**
   * The icon of an issue level, at the start of a message. Its box is 1 line high, so in a row that aligns its items
   * to the start, the icon sits on the message's first line, however many lines follow. It sits 0.1em below the
   * line's middle: at the middle of the small letters, which most of a line is. The message says the problem, so
   * the icon is hidden from screen readers.
   */
  let { level }: { level: Issue['level'] } = $props();

  const Icon = $derived(LEVEL_ICONS[level]);
</script>

<span class="flex h-lh shrink-0 items-center" aria-hidden="true">
  <Icon class="size-3.5 translate-y-[0.1em]" />
</span>
