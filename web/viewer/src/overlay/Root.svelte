<script lang="ts">
  import type { Snippet } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';

  import { provideOverlay } from './context';
  import { destination, members, reorder, resize, sized, type Drop } from './interaction';
  import { arrange, edges, resolve, same, type Frames, type Item, type Layout } from './layout';
  import { preferredSize } from './sizing';

  let { layout = $bindable<Layout>({}), children }: { layout?: Layout; children: Snippet } = $props();
  const registrations = new SvelteSet<Item>();
  let bounds: HTMLDivElement;
  let width = $state(0),
    height = $state(0),
    gap = $state(12);
  const root = $derived({ width, height });
  const entries = $derived([...registrations].filter((i) => i.ranges.length));
  const interactive = $derived(entries.some((i) => i.movable || i.resizable));
  function solve(next: Layout) {
    const items = entries.map((item) => resolve(item, next));
    return { items, frames: arrange(root, items, gap) };
  }
  const settled = $derived(solve(layout));
  // Only a completed gesture writes preferences. Neither a preview nor
  // automatic reflow can overwrite a requested size.
  let gesture = $state.raw<{ id: string; operation: 'move' | 'resize' }>();
  const active = $derived(gesture && settled.items.find((item) => item.id === gesture?.id));
  let draft = $state.raw<{ layout: Layout; frames: Frames; drop?: Drop }>();
  const target = $derived(active && draft?.drop && draft.frames.get(active.id));
  let announcement = $state('');

  function valid(next: Frames) {
    return [...settled.frames.keys()].every((id) => next.has(id));
  }
  function project(id: string, drop: Drop) {
    const next = reorder(layout, settled.items, id, drop);
    const result = solve(next);
    if (valid(result.frames) && result.frames.has(id)) return { layout: next, frames: result.frames, drop };
  }
  function cancel() {
    gesture = undefined;
    draft = undefined;
  }
  function commit(id: string, value: NonNullable<typeof draft>) {
    const { drop, frames } = value;
    const box = frames.get(id)!;
    announcement = drop
      ? drop.edge + ' ' + drop.align + ', position ' + (drop.index + 1)
      : Math.round(box.width) + ' by ' + Math.round(box.height);
    layout = value.layout;
  }
  provideOverlay({
    register(item) {
      if ([...registrations].some((other) => other.id === item.id))
        throw new Error('Duplicate overlay item ID: ' + item.id);
      registrations.add(item);
      return () => {
        if (gesture?.id === item.id) cancel();
        registrations.delete(item);
      };
    },
    get resizing() {
      return gesture?.operation === 'resize';
    },
    frame(id) {
      // Make room at the insertion point. Only the dragged panel stays
      // relative to its original box, so it remains under the pointer.
      return draft && (!draft.drop || gesture?.id !== id) ? draft.frames.get(id) : settled.frames.get(id);
    },
    position(id) {
      return settled.items.find((i) => i.id === id);
    },
    start(id, operation) {
      cancel();
      gesture = { id, operation };
    },
    preview(x, y) {
      if (!active) return;
      const rect = bounds.getBoundingClientRect();
      const drop = destination(root, settled.items, settled.frames, active.id, x - rect.left, y - rect.top);
      draft = drop && project(active.id, drop);
    },
    move(id, to, step) {
      const item = settled.items.find((i) => i.id === id);
      if (!item) return;
      const group = members(settled.items, '', to);
      const index = step === undefined ? members(settled.items, id, to).length : group.indexOf(item) + step;
      if (index < 0 || (step !== undefined && index >= group.length)) return;
      const next = project(id, { ...to, index });
      if (next) commit(id, next);
    },
    resize(dx, dy) {
      if (!active) return;
      const item = active;
      const before = settled.frames.get(item.id);
      if (!before) return;
      const requested = resize(root, settled.items, settled.frames, item, dx, dy, gap);
      const current = draft?.frames.get(item.id)?.index ?? before.index;
      const trial = arrange(
        root,
        settled.items.map((i) => (i === item ? { ...i, size: requested, current } : i)),
        gap
      );
      const box = trial.get(item.id);
      if (!box || !valid(trial)) return;
      if (item.resizable === 'horizontal' && box.height !== before.height) return;
      if (item.resizable === 'vertical' && box.width !== before.width) return;
      const size = preferredSize(item.size ?? null, before, box);
      if (!size) {
        draft = undefined;
        return;
      }
      const next = sized(layout, item, size);
      // Reaching an obstruction cannot evict a neighbor or force it to shrink.
      for (const other of settled.items) {
        const a = settled.frames.get(other.id),
          b = trial.get(other.id);
        if (other === item || !a) continue;
        if (!b || b.width !== a.width || b.height !== a.height || (!same(item, other) && (b.x !== a.x || b.y !== a.y)))
          return;
      }
      draft = { layout: next, frames: trial };
    },
    reset(id) {
      const item = settled.items.find((i) => i.id === id);
      if (item) layout = sized(layout, item);
    },
    finish(save) {
      if (save && active && draft) commit(active.id, draft);
      cancel();
    }
  });
</script>

<div class="overlay">
  <div class="bounds" bind:this={bounds} bind:clientWidth={width} bind:clientHeight={height}>
    {#if interactive}<div class="gap" bind:clientWidth={gap}></div>{/if}
    {#if gesture?.operation === 'move'}
      {#each edges as edge (edge)}
        <div class="guide {edge}" class:active={draft?.drop?.edge === edge}></div>
      {/each}
    {/if}
    {#if target}
      <div
        class="target frame-overlay ring-accent-fg!"
        style:left={target.x + 'px'}
        style:top={target.y + 'px'}
        style:width={target.width + 'px'}
        style:height={target.height + 'px'}
      ></div>
    {/if}
    {#if interactive}<span class="sr-only" role="status">{announcement}</span>{/if}
  </div>
  {@render children()}
</div>

<style>
  .overlay {
    position: absolute;
    inset: 0;
    pointer-events: none;
    overflow: clip;
  }
  .bounds {
    position: absolute;
    inset: var(--overlay-inset, 0.75rem);
  }
  .gap {
    position: absolute;
    width: max(12px, var(--overlay-gap, 0.75rem));
  }
  .target {
    position: absolute;
    z-index: 2;
    opacity: 0.62;
    pointer-events: none;
  }

  .guide {
    position: absolute;
    color: var(--fg-muted);
    opacity: 0.25;
    pointer-events: none;
  }
  .guide.active {
    color: var(--accent);
    opacity: 0.9;
  }
  /* Fade inward from the edge and taper the ends near the fixed controls. */
  .guide.top,
  .guide.bottom {
    inset-inline: 0;
    height: 1rem;
    background: linear-gradient(to bottom, currentColor, transparent);
    mask-image: linear-gradient(to right, transparent, black 8% 92%, transparent);
  }
  .guide.left,
  .guide.right {
    inset-block: 0;
    width: 1rem;
    background: linear-gradient(to right, currentColor, transparent);
    mask-image: linear-gradient(to bottom, transparent, black 8% 92%, transparent);
  }
  .guide.top {
    top: 0;
  }
  .guide.bottom {
    bottom: 0;
    rotate: 180deg;
  }
  .guide.left {
    left: 0;
  }
  .guide.right {
    right: 0;
    rotate: 180deg;
  }
</style>
