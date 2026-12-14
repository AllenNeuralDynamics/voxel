<script lang="ts">
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import type { DocsNav, DocsPage, DocsPlace } from '$lib/nav';
  import type { SidebarItem, SidebarView } from '$lib/sidebar';
  import { cn } from '@voxel/kit/cn';
  import { ArrowLeft, ChevronRight } from '@voxel/kit/icons';

  let { docs, place, stacked = false }: { docs: DocsNav; place?: DocsPlace; stacked?: boolean } = $props();

  const view = $derived(place?.view ?? docs.sidebar);
  const overview = $derived(docs.overviews.get(view));
  const loose = $derived(view.items.filter((item) => typeof item === 'string' || 'route' in item));
  const sections = $derived(
    view.items.flatMap((item) => (typeof item !== 'string' && 'items' in item && docs.start(item) ? [item] : []))
  );

  /** The view the page list last showed, so a new view starts at the top of the list. */
  let listedView: SidebarView | null = null;

  /** Scrolls the page list, and only the list, so a hidden row of the open page shows in its middle. A new view
   * starts at the top. */
  function showCurrentRow(nav: HTMLElement): void {
    if (view !== listedView) nav.scrollTop = 0;
    listedView = view;
    if (!place) return;
    const row = nav.querySelector(`a[href="${resolve(place.page.route)}"]`);
    if (!row) return;
    const list = nav.getBoundingClientRect();
    const box = row.getBoundingClientRect();
    if (box.top >= list.top && box.bottom <= list.bottom) return;
    nav.scrollTop += box.top - list.top - (list.height - box.height) / 2;
  }
</script>

{#snippet row(item: DocsPage, trailing = false, accessibleLabel?: string, insetLabel = false)}
  {@const selected = item.route === (place?.page.route ?? page.url.pathname)}
  <a
    href={resolve(item.route)}
    aria-label={accessibleLabel}
    class={cn(
      '-ml-px flex h-ui-sm items-center gap-2 border-l pr-2 pl-3 text-base focus-visible:outline-2 focus-visible:outline-focus',
      selected ? 'border-fg font-medium text-fg' : 'border-transparent text-fg-muted hover:text-fg'
    )}
    aria-current={selected ? (item.route === page.url.pathname ? 'page' : 'location') : undefined}
  >
    <span class={cn('flex-1 truncate', insetLabel && 'ml-[calc(var(--spacing)*3+1px)]')}>{item.label}</span>
    {#if trailing}<ChevronRight class="size-3.5 shrink-0 text-fg-faint" aria-hidden="true" />{/if}
  </a>
{/snippet}

{#snippet items(entries: readonly SidebarItem[])}
  {#each entries as item}
    {#if typeof item === 'string' || 'route' in item}
      {@const shown = docs.page(item)}
      {#if shown}<li>{@render row(shown)}</li>{/if}
    {:else}
      {@const shown = item.pages.flatMap((entry) => docs.page(entry) ?? [])}
      {@const overview = item.overviewFirst && item.pages.length ? docs.page(item.pages[0]) : undefined}
      {#if shown.length}
        <li class="page-group" role="group" aria-label={overview?.label}>
          <ul>
            {#each shown as link (link.route)}
              {@const followsOverview = !!overview && link.route !== overview.route}
              <li>
                {@render row(
                  link,
                  docs.places.get(link.route)?.view !== view,
                  link.accessibleLabel ?? (followsOverview ? `${overview?.label} ${link.label}` : undefined),
                  followsOverview
                )}
              </li>
            {/each}
          </ul>
        </li>
      {/if}
    {/if}
  {/each}
{/snippet}

<!-- Stacked, its first row's text lines up with the breadcrumb, whose row is ui-xs high, not ui-sm. -->
<nav
  {@attach stacked ? showCurrentRow : undefined}
  aria-label="Pages"
  class={cn(
    'flex min-h-0 flex-1 flex-col overflow-y-auto px-2',
    stacked ? 'mt-[calc(var(--docs-top-gap)-(var(--ui-sm)-var(--ui-xs))/2)]' : 'pt-2'
  )}
>
  {#if overview}
    <div class="flex shrink-0 flex-col px-2 pb-3">
      <a
        href={resolve(overview.route)}
        class="mb-2 -ml-1 flex h-ui-sm items-center gap-1 self-start rounded-md pr-2 pl-0.5 text-base text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
      >
        <ArrowLeft class="size-4" aria-hidden="true" />{overview.label}
      </a>
      <h2 class="flex h-ui-sm items-center text-lg font-semibold">{view.label}</h2>
    </div>
  {/if}
  {#if loose.length}
    <ul class="mb-4 ml-2 flex shrink-0 flex-col border-l border-line-faint">
      {#each loose as item (typeof item === 'string' ? item : item.route)}
        {@const shown = docs.page(item)}
        {#if shown}<li>
            {@render row(shown, docs.places.get(shown.route)?.view !== view && docs.folders.has(shown.route))}
          </li>{/if}
      {/each}
    </ul>
  {/if}
  {#each sections as section, index (section.label)}
    {@const id = `${stacked ? 'side' : 'menu'}-${section.label.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`}
    <div
      class={cn('z-10 flex h-ui-sm shrink-0 items-center px-2', stacked && 'sticky bg-shell')}
      style:top={stacked ? `calc(${index} * var(--ui-sm))` : undefined}
      style:bottom={stacked ? `calc(${sections.length - 1 - index} * var(--ui-sm))` : undefined}
    >
      <h2 id="{id}-heading" class="text-xs font-semibold tracking-wider text-fg-muted uppercase">
        {#if stacked}
          <button
            type="button"
            class="uppercase hover:text-fg"
            onclick={() => document.getElementById(id)?.scrollIntoView({ block: 'start', behavior: 'smooth' })}
            >{section.label}</button
          >
        {:else}
          {section.label}
        {/if}
      </h2>
    </div>
    <ul
      {id}
      aria-labelledby="{id}-heading"
      class="ml-2 flex shrink-0 flex-col border-l border-line-faint"
      style:scroll-margin-top={stacked ? `calc(${index + 1} * var(--ui-sm))` : undefined}
    >
      {@render items(section.items)}
    </ul>
    <div class="h-4 shrink-0"></div>
  {/each}
</nav>

<style>
  li + .page-group,
  .page-group + li {
    margin-block-start: calc(var(--spacing) * 2);
  }
</style>
