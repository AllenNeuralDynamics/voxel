<script lang="ts">
  import type { SampleDetail, SampleRelative } from '$lib/api/generated';
  import { distinctLabels } from '$lib/ui/labels';
  import { Dialog } from '@voxel/kit';

  import { useSamples } from '../directory.svelte';

  let { sample }: { sample: SampleDetail } = $props();
  const directory = useSamples();
  const labels = $derived(distinctLabels([sample, ...sample.parents, ...sample.children].map((s) => [s.id, s.name])));
</script>

{#snippet relative(item: SampleRelative)}
  <a
    class="node bg-pane text-fg underline-offset-2 hover:underline"
    href={directory.href(item.id)}
    title={item.type_name + ' / ' + item.id}
  >
    {labels.get(item.id)}
    {#if item.archived_at}<span class="block text-xs text-fg-muted">Archived</span>{/if}
  </a>
{/snippet}

{#snippet branch(items: SampleRelative[], parents: boolean)}
  {#if items.length}
    {@const label = parents ? 'Derived from' : 'Derived samples'}
    <div class="branch" class:parents>
      <ul aria-label={label}>
        {#each items.slice(0, items.length > 3 ? 2 : 3) as item (item.id)}
          <li>{@render relative(item)}</li>
        {/each}
        {#if items.length > 3}
          <li>
            <Dialog.Root>
              <Dialog.Trigger
                class="block w-full cursor-pointer rounded-md bg-pane px-2 py-1.5 text-fg underline-offset-2 hover:underline"
                aria-label={items.length - 2 + ' more ' + (parents ? 'parents' : 'derived samples')}
              >
                {items.length - 2} more
              </Dialog.Trigger>
              <Dialog.Content size="sm">
                <Dialog.Header>
                  <Dialog.Title>{parents ? 'Parent samples' : 'Derived samples'}</Dialog.Title>
                  <Dialog.Description>{sample.name}</Dialog.Description>
                </Dialog.Header>
                <ul class="grid max-h-[60vh] gap-1 overflow-y-auto text-sm">
                  {#each items as item (item.id)}
                    <li>{@render relative(item)}</li>
                  {/each}
                </ul>
              </Dialog.Content>
            </Dialog.Root>
          </li>
        {/if}
      </ul>
    </div>
  {/if}
{/snippet}

{#if sample.parents.length || sample.children.length}
  <div class="frame-tinted p-3 text-center text-sm">
    {@render branch(sample.parents, true)}
    <div class="node mx-auto w-fit bg-element-selected font-medium ring-1 ring-line-muted" aria-current="true">
      {labels.get(sample.id)}
      <span class="block text-xs font-normal text-fg-muted">{sample.type_name}</span>
    </div>
    {@render branch(sample.children, false)}
  </div>
{:else}
  <p class="frame-tinted px-3 py-2 text-sm text-fg-muted">No linked samples</p>
{/if}

<style>
  .node {
    display: block;
    border-radius: var(--radius-md);
    padding: 0.4rem 0.65rem;
    overflow-wrap: anywhere;
  }
  .branch {
    display: flex;
    flex-direction: column;
  }
  .branch.parents {
    flex-direction: column-reverse;
  }
  .branch > ul {
    display: flex;
    justify-content: center;
  }
  .branch > ul > li {
    position: relative;
    flex: 1;
    min-width: 0;
    max-width: 60%;
    padding: 0.85rem 0.25rem 0;
  }
  .parents > ul > li {
    padding-block: 0 0.85rem;
    align-self: end;
  }
  .branch::before,
  .branch > ul > li::before,
  .branch > ul > li::after {
    content: '';
    height: 0.85rem;
    border-inline-start: 1px solid var(--line);
  }
  .branch::before {
    align-self: center;
  }
  .branch > ul > li::before,
  .branch > ul > li::after {
    position: absolute;
    inset: 0 0 auto 50%;
  }
  .branch > ul > li::after {
    inset-inline: 0 50%;
    border: 0;
  }
  .branch > ul > li:not(:last-child)::before,
  .branch > ul > li:not(:first-child)::after {
    border-top: 1px solid var(--line);
  }
  .parents > ul > li::before,
  .parents > ul > li::after {
    top: auto;
    bottom: 0;
    transform: scaleY(-1);
  }
</style>
