<script lang="ts" generics="T extends { href: string; label: string }">
  import type { Snippet } from 'svelte';

  import { cn } from '@voxel/kit/cn';

  /**
   * A row of pages of 1 thing, each a link with a line under the open one. The row scrolls sideways when the tabs do
   * not fit.
   */
  interface Props {
    tabs: T[];
    open: T;
    label: string;
    /** After a tab's text, such as a count. */
    after?: Snippet<[tab: T]>;
    /** At the right end of the row. */
    end?: Snippet;
    class?: string;
  }

  let { tabs, open, label, after, end, class: className }: Props = $props();
</script>

<nav class={cn('flex shrink-0 items-stretch overflow-x-auto border-b border-line-muted', className)} aria-label={label}>
  {#each tabs as tab (tab.href)}
    {@const selected = tab === open}
    <a
      href={tab.href}
      aria-current={selected ? 'page' : undefined}
      class={[
        'relative inline-flex items-center px-[0.8rem] whitespace-nowrap outline-none hover:text-fg focus-visible:bg-element-hover',
        selected ? 'text-fg' : 'text-fg-muted'
      ]}
    >
      <span
        class={[
          'relative flex items-center self-stretch',
          selected && 'after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 after:rounded-t-xs after:bg-fg'
        ]}>{tab.label}</span
      >
      {@render after?.(tab)}
    </a>
  {/each}
  {@render end?.()}
</nav>
