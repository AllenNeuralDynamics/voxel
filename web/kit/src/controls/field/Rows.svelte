<script lang="ts">
  import type { Snippet } from 'svelte';

  import { cn } from '../../utils/cn';

  /**
   * The grid that `Field.Row`s share: a column of labels, then their controls. The label column is as wide as its
   * longest label, up to `--field-label-max` (12rem unless set); a longer label wraps.
   */
  const { class: className, children }: { class?: string; children: Snippet } = $props();
</script>

<div
  class={cn(
    'grid min-w-0 grid-cols-[fit-content(var(--field-label-max,12rem))_minmax(0,1fr)] items-start gap-x-3 gap-y-2',
    className
  )}
>
  {@render children()}
</div>
