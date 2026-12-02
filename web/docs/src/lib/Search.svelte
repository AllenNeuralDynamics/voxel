<script lang="ts">
  import written from 'virtual:docs-pages';

  import { goto } from '$app/navigation';
  import { DocsNav, DRAFTS } from '$lib/nav';
  import { SIDEBAR } from '$lib/sidebar';
  import { Dialog } from '@voxel/kit';
  import { Search } from '@voxel/kit/icons';

  interface Entry {
    route: string;
    title: string;
    headings: { id: string; text: string }[];
    text: string;
  }

  interface Hit {
    href: string;
    title: string;
    where: string;
    detail: string;
    score: number;
  }

  /** The app's own pages, which search knows by their sidebar label only. */
  const APP_PAGES: Entry[] = [...DocsNav.ALL.places.values()].flatMap((place) =>
    place.page.route in written ? [] : [{ route: place.page.route, title: place.page.label, headings: [], text: '' }]
  );

  let open = $state(false);
  let query = $state('');
  let active = $state(0);
  let pages = $state.raw<Entry[]>([]);

  const hits: Hit[] = $derived.by(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    const shown = DocsNav.current === DocsNav.ALL ? pages : pages.filter((entry) => !DRAFTS.has(entry.route));
    return [...shown, ...APP_PAGES]
      .flatMap((entry) => {
        const title = entry.title.toLowerCase();
        const text = entry.text.toLowerCase();
        const named = words.every((word) => title.includes(word));
        const heading = named
          ? undefined
          : entry.headings.find((item) => words.every((word) => item.text.toLowerCase().includes(word)));
        if (!words.every((word) => title.includes(word) || text.includes(word) || heading)) return [];
        const score = words.reduce(
          (sum, word) => sum + (title.includes(word) ? 10 : 0) + (heading ? 5 : 0) + (text.includes(word) ? 1 : 0),
          0
        );
        const at = text.indexOf(words[0] ?? '');
        const snippet = at < 0 ? '' : `${at > 40 ? '…' : ''}${entry.text.slice(Math.max(0, at - 40), at + 80)}…`;
        const place = DocsNav.ALL.places.get(entry.route);
        const where = [place?.view === SIDEBAR ? undefined : place?.view.label, place?.section?.label];
        return [
          {
            href: heading ? `${entry.route}#${heading.id}` : entry.route,
            title: entry.title,
            where: where.filter(Boolean).join(' · '),
            detail: heading?.text ?? snippet,
            score
          }
        ];
      })
      .sort((a, b) => b.score - a.score)
      .slice(0, 8);
  });

  async function show(): Promise<void> {
    open = true;
    if (!pages.length) {
      const all = (await import('virtual:docs-search')).default;
      pages = all;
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
    } else if (event.key === 'Enter') {
      const hit = hits[active];
      if (!hit) return;
      event.preventDefault();
      open = false;
      void goto(hit.href);
    }
  }

  $effect(() => {
    void query;
    active = 0;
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
      <ul class="flex max-h-[60vh] flex-col overflow-y-auto p-1.5">
        {#each hits as hit, index (hit.href)}
          <li>
            <a
              href={hit.href}
              onclick={() => (open = false)}
              onmouseenter={() => (active = index)}
              class={[
                'flex flex-col gap-0.5 rounded-md px-3 py-2',
                index === active ? 'bg-element-selected' : 'hover:bg-element-hover'
              ]}
            >
              <span class="flex items-baseline gap-2">
                <span class="text-base text-fg">{hit.title}</span>
                <span class="text-sm text-fg-muted">{hit.where}</span>
              </span>
              {#if hit.detail}
                <span class="truncate text-sm text-fg-muted">{hit.detail}</span>
              {/if}
            </a>
          </li>
        {/each}
      </ul>
    {:else if query.trim()}
      <p class="px-4 py-6 text-base text-fg-muted">No pages match.</p>
    {/if}
  </Dialog.Content>
</Dialog.Root>
