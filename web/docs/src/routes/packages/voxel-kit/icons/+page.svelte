<script lang="ts">
  import type { Component } from 'svelte';
  import type { SvelteHTMLElements } from 'svelte/elements';

  import DocsHeader from '$lib/DocsHeader.svelte';
  import { TextBox, toast } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import * as icons from '@voxel/kit/icons';
  import { Flashlight, Microscope, Video } from '@voxel/kit/icons';

  import { styles } from '../guide-styles';

  type Icon = Component<SvelteHTMLElements['svg']>;

  const ALL = Object.entries(icons as Record<string, Icon>).sort(([a], [b]) => a.localeCompare(b));
  const SIZES = ['size-3', 'size-3.5', 'size-4', 'size-5', 'size-6'];
  const IN_USE = [Microscope, Flashlight, Video];

  let query = $state('');
  const shown = $derived(ALL.filter(([name]) => name.toLowerCase().includes(query.trim().toLowerCase())));

  function copy(name: string): void {
    reportFailure(navigator.clipboard.writeText(name).then(() => toast.success(`Copied ${name}`)));
  }
</script>

<DocsHeader title="Icons">
  {#snippet trailing()}
    <span class="text-sm text-fg-muted tabular-nums">{shown.length} of {ALL.length}</span>
    <TextBox
      live
      size="sm"
      value={query}
      onChange={(text) => (query = text)}
      placeholder="Filter"
      aria-label="Filter icons"
      class="w-56"
    />
  {/snippet}
</DocsHeader>

<div class={styles.body}>
  <section class={styles.section}>
    <h2 class={styles.heading}>Sizes</h2>
    <div class="flex flex-wrap items-end gap-x-10 gap-y-4 px-1">
      {#each SIZES as size (size)}
        <figure class="flex flex-col items-center gap-3">
          <span class="flex items-end gap-2 text-fg">
            {#each IN_USE as Glyph, index (index)}<Glyph class={size} />{/each}
          </span>
          <figcaption class={styles.code}>{size}</figcaption>
        </figure>
      {/each}
      <figure class="flex flex-col items-center gap-3">
        <span class="flex items-end gap-2 text-fg">
          {#each IN_USE as Glyph, index (index)}<Glyph class="size-6 **:stroke-[1.25]" />{/each}
        </span>
        <figcaption class={styles.code}>size-6, stroke 1.25</figcaption>
      </figure>
    </div>
  </section>

  <section class={styles.section}>
    <h2 class={styles.heading}>Set</h2>
    {#if shown.length}
      <ul class="grid grid-cols-[repeat(auto-fill,minmax(7.5rem,1fr))] gap-1">
        {#each shown as [name, Glyph] (name)}
          <li>
            <button
              type="button"
              class="flex h-24 w-full flex-col items-center justify-center gap-3 rounded-lg text-fg-muted transition-colors hover:bg-tint-hover hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
              title="Copy {name}"
              onclick={() => copy(name)}
            >
              <Glyph class="size-5" aria-hidden="true" />
              <span class="max-w-full truncate px-2 text-xs">{name}</span>
            </button>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="px-1 text-base text-fg-muted">No icon matches “{query}”.</p>
    {/if}
  </section>
</div>
