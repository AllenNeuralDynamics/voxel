<script lang="ts" generics="T">
  import { onDestroy, type Snippet } from 'svelte';
  import { flip } from 'svelte/animate';

  import * as ScrollArea from '../../shadcn/scroll-area';
  import type { SortableLayout } from './placement';
  import { setSortableContext, SortableState } from './sortable.svelte';

  interface Props {
    items: T[];
    /** Stable, unique identity shared by the rendered item, its drag handle and its position in the list. */
    key: (item: T) => string;
    /** Called on drop when the key order changed. Use the supplied order to update the source list. */
    onReorder: (reordered: T[]) => void;
    /** Wrap each entry in Sortable.Item so it can be measured, and pass the same entry to its Sortable.Handle. */
    item: Snippet<[T, number]>;
    /** Use flow for items that wrap into rows. It selects the nearest row, then a horizontal position within it. */
    layout?: SortableLayout;
    /** Pointer travel in CSS pixels before a press becomes a drag. */
    threshold?: number;
    /** Layout and padding of the sortable list, inside the scroll viewport. */
    class?: string;
    /** Layout of the box around each entry, which the list moves when the order changes. */
    itemClass?: string;
    /** Sizing, borders, and positioning of the outer scroll container. */
    containerClass?: string;
    /**
     * Scrolls in its own box, which keeps the wheel when it reaches an end. Off, the list is a plain box inside a
     * scrolling page: the wheel reaches the page, and a drag does not scroll by itself near the edges.
     */
    scroll?: boolean;
    ariaLabel?: string;
    flipDuration?: number;
  }

  let {
    items,
    key,
    onReorder,
    item,
    layout = 'vertical',
    threshold = 4,
    class: className = '',
    itemClass = '',
    containerClass = '',
    scroll = true,
    ariaLabel = 'Sortable list',
    flipDuration = 120
  }: Props = $props();

  const list = new SortableState<T>();
  let viewport = $state<HTMLDivElement | null>(null);
  setSortableContext(list);
  onDestroy(() => list.dispose());

  $effect(() => {
    if (viewport) return list.attach(viewport);
  });

  $effect(() => {
    list.key = key;
    list.onReorder = onReorder;
    list.layout = layout;
    list.threshold = threshold;
    list.sync(items);
  });
</script>

{#snippet entries()}
  <div class={className}>
    {#each list.items as entry, index (list.key(entry))}
      <div class={itemClass} animate:flip={{ duration: flipDuration }}>
        {@render item(entry, index)}
      </div>
    {/each}
  </div>
{/snippet}

{#if scroll}
  <ScrollArea.Root
    bind:viewportRef={viewport}
    class={containerClass}
    orientation={layout === 'horizontal' ? 'horizontal' : 'vertical'}
    viewportProps={{
      'aria-label': ariaLabel,
      role: 'region',
      class: 'overscroll-contain [overflow-anchor:none]'
    }}
  >
    {@render entries()}
  </ScrollArea.Root>
{:else}
  <div bind:this={viewport} class={containerClass} aria-label={ariaLabel} role="region">
    {@render entries()}
  </div>
{/if}
