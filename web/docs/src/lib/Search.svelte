<script lang="ts">
  import written from 'virtual:docs-pages';

  import { goto } from '$app/navigation';
  import { DocsNav, DRAFTS } from '$lib/nav';
  import { Dialog } from '@voxel/kit';
  import { Search } from '@voxel/kit/icons';

  import { search, type SearchPage } from './search';

  /** The app's own pages, which search knows by their sidebar label only. */
  const APP_PAGES: SearchPage[] = [...DocsNav.ALL.places.values()].flatMap((place) =>
    place.page.route in written ? [] : [{ route: place.page.route, title: place.page.label, sections: [] }]
  );

  let open = $state(false);
  let query = $state('');
  let active = $state(0);
  let pages = $state.raw<SearchPage[]>([]);
  let loading = $state(false);
  let list = $state<HTMLUListElement>();
  let failed = $state(false);

  const hits = $derived.by(() => {
    if (loading || !query.trim()) return [];
    const shown = DocsNav.current === DocsNav.ALL ? pages : pages.filter((entry) => !DRAFTS.has(entry.route));
    return search([...shown, ...APP_PAGES], query).map((hit) => {
      const place = DocsNav.ALL.places.get(hit.route);
      const view = place?.view === DocsNav.ALL.sidebar ? undefined : place?.view.label;
      const where = [view, place?.section?.label, ...hit.context].filter(Boolean).join(' · ');
      return { ...hit, where };
    });
  });

  function select(href: string, event?: MouseEvent): void {
    if (event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.altKey) return;
    event?.preventDefault();
    open = false;
    void goto(href);
  }

  async function show(): Promise<void> {
    open = true;
    loading = true;
    failed = false;
    try {
      const { default: docs, packages } = await import('virtual:docs-search');
      pages = docs;
      const visible = packages.filter((pkg) => !pkg.draft || DocsNav.current === DocsNav.ALL);
      const api = await Promise.all(visible.map((pkg) => pkg.load()));
      pages = [...docs, ...api.flat()];
    } catch {
      failed = true;
    } finally {
      loading = false;
    }
  }

  function onWindowKey(event: KeyboardEvent): void {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      void show();
    }
  }

  function onInputKey(event: KeyboardEvent): void {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      active = (active + step + hits.length) % Math.max(hits.length, 1);
      list?.children[active]?.scrollIntoView({ block: 'nearest' });
    } else if (event.key === 'Enter') {
      const hit = hits[active];
      if (!hit) return;
      event.preventDefault();
      select(hit.href);
    }
  }

  $effect(() => {
    void query;
    active = 0;
    if (list) list.scrollTop = 0;
  });

  $effect(() => {
    if (!open) query = '';
  });
</script>

<svelte:window onkeydown={onWindowKey} />

<button
  type="button"
  onclick={() => void show()}
  aria-label="Search"
  class="@min-docs-bar/docs:w-64 @min-docs-bar/docs:justify-start flex h-ui-md w-ui-md items-center justify-center gap-2 rounded-md border border-control-line bg-element-bg px-2.5 text-base text-fg-muted hover:border-control-line-hover hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
>
  <Search class="size-4 shrink-0" aria-hidden="true" />
  <span class="@min-docs-bar/docs:inline hidden flex-1 text-left">Search</span>
  <kbd class="@min-docs-bar/docs:inline hidden font-sans text-sm">⌘K</kbd>
</button>

<Dialog.Root bind:open>
  <Dialog.Content size="lg" showCloseButton={false} class="top-[15vh] translate-y-0 gap-0 p-0">
    <Dialog.Title class="sr-only">Search the docs</Dialog.Title>
    <label class="flex h-12 items-center gap-2.5 border-b border-line-muted px-4">
      <Search class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />
      <span class="sr-only">Search</span>
      <input
        bind:value={query}
        onkeydown={onInputKey}
        placeholder="Search"
        class="h-full min-w-0 flex-1 bg-transparent text-lg outline-none placeholder:text-fg-faint"
      />
    </label>
    {#if hits.length}
      <ul bind:this={list} class="flex max-h-[60vh] flex-col overflow-y-auto p-1.5">
        {#each hits as hit, index (hit.href)}
          <li>
            <a
              href={hit.href}
              onclick={(event) => select(hit.href, event)}
              onmouseenter={() => (active = index)}
              class={[
                'flex flex-col gap-0.5 rounded-md px-3 py-2',
                index === active ? 'bg-element-selected' : 'hover:bg-element-hover'
              ]}
            >
              <span class="flex flex-wrap items-baseline gap-x-2">
                <span class="text-base wrap-anywhere text-fg">{hit.title}</span>
                <span class="truncate text-sm text-fg-muted">{hit.where}</span>
              </span>
              {#if hit.detail}
                <span class="line-clamp-2 text-sm wrap-anywhere text-fg-muted">{hit.detail}</span>
              {/if}
            </a>
          </li>
        {/each}
      </ul>
    {:else if query.trim() && !failed}
      <p class="px-4 py-6 text-base text-fg-muted">{loading ? 'Searching…' : 'No matches.'}</p>
    {/if}
    {#if failed}
      <p class="px-4 py-3 text-base text-fg-muted">Some results are unavailable. Reload to retry.</p>
    {/if}
  </Dialog.Content>
</Dialog.Root>
