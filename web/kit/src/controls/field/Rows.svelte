<script lang="ts">
  import type { Snippet } from 'svelte';

  import { cn } from '../../utils/cn';

  /**
   * The grid that `Field.Row`s share: a column of labels, then their controls. The label column is as wide as its
   * longest label, hidden rows included, up to `--field-label-max` (12rem unless set); a longer label wraps.
   */
  const { class: className, children }: { class?: string; children: Snippet } = $props();
</script>

<!-- The space between the items is a margin, not a row gap: a gap would also come after a hidden row, which is 0
     high. Each shown item after another shown item gets it. -->
<div
  class={cn(
    'grid min-w-0 grid-cols-[fit-content(var(--field-label-max,12rem))_minmax(0,1fr)] items-start gap-x-3',
    '[&>:not([data-hidden])~:not([data-hidden])]:mt-2',
    className
  )}
>
  {@render children()}
</div>
