<script lang="ts">
  import './layout.css';
  // Applies the saved theme before any page renders.
  import '@voxel/kit/style';

  import { afterNavigate } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import type { Pathname } from '$app/types';
  import DocsSidebar from '$lib/DocsSidebar.svelte';
  import { DocsNav, DRAFTS } from '$lib/nav';
  import Search from '$lib/Search.svelte';
  import {
    Badge,
    Breadcrumb,
    buttonVariants,
    DropdownMenu,
    Popover,
    RadioBar,
    Select,
    Toaster,
    Tooltip,
    VoxelLogo
  } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { ChevronDown, Github, PanelLeft, Settings } from '@voxel/kit/icons';
  import { DENSITIES, ModeSwitch, type ThemeId, themes } from '@voxel/kit/style';

  let { children } = $props();

  /** The narrow screen's bar under the top bar, and its 2 lists; each closes when a page or heading opens. */
  let phoneBar = $state<HTMLElement | null>(null);
  let pagesOpen = $state(false);
  let outlineOpen = $state(false);
  afterNavigate(() => {
    pagesOpen = false;
    outlineOpen = false;
  });
  const outline: { depth: number; id: string; text: string; outline?: string }[] = $derived(
    (page.data.headings ?? []).filter((heading: { depth: number }) => heading.depth >= 2)
  );

  const docs = $derived(DocsNav.current);
  const place = $derived(docs.places.get(page.url.pathname));
  const folder = $derived(docs.folders.get(page.url.pathname));
  /** A written page's own title, else its sidebar label or its folder's. */
  const title: string | undefined = $derived(page.data.title || place?.page.label || folder?.label);
  const draft = $derived(DRAFTS.has(page.url.pathname));
  const prefs = $derived(themes.prefs.get());
  const THEMES = {
    light: themes.list.filter((theme) => theme.swatches.light),
    dark: themes.list.filter((theme) => theme.swatches.dark)
  };

  /** The parents of the open page: the docs' home page, then each folder it sits in. */
  const crumbs: { label: string; route?: Pathname }[] = $derived.by(() => {
    const path = page.url.pathname;
    const parts = path.split('/').filter(Boolean);
    const folders = parts.slice(0, -1).flatMap((_, i) => {
      const route = `/${parts.slice(0, i + 1).join('/')}`;
      const found = docs.folders.get(route);
      return found ? [{ label: found.label, route: route as Pathname }] : [];
    });
    return [{ label: 'Docs', route: path === '/' ? undefined : '/' }, ...folders];
  });
</script>

<svelte:head><title>{(title ? `${title} · ` : '') + 'Voxel Docs'}</title></svelte:head>

<Tooltip.Provider delayDuration={300}>
  <div class="@container/docs min-h-screen bg-shell text-fg">
    <header class="sticky top-0 z-30 border-b border-line-muted bg-shell">
      <div
        class="@min-docs-sidebar/docs:grid-cols-[var(--docs-sidebar-width)_minmax(0,1fr)] mx-auto grid h-app-bar max-w-(--docs-max-width) grid-cols-[auto_minmax(0,1fr)] items-center"
      >
        <a
          href={resolve('/')}
          class="ml-4 flex shrink-0 items-center gap-2.5 justify-self-start rounded-md text-xl font-semibold focus-visible:outline-2 focus-visible:outline-focus"
        >
          <VoxelLogo class="size-7 shrink-0" /><span>Voxel <span class="font-normal text-fg-muted">Docs</span></span>
        </a>
        <div class="@min-docs-bar/docs:gap-3 flex min-w-0 items-center gap-0.5 px-(--docs-gutter)">
          <Search />
          <span class="@max-docs-bar/docs:order-first flex-1"></span>
          <div class="-mr-2 flex items-center gap-0.5">
            <a
              href="https://github.com/AllenNeuralDynamics/voxel"
              target="_blank"
              rel="noreferrer"
              title="Repository"
              aria-label="Repository"
              class={cn(buttonVariants({ variant: 'ghost', size: 'icon' }), 'text-fg-muted')}
            >
              <Github class="size-4" aria-hidden="true" />
            </a>
            <DropdownMenu.Root>
              <DropdownMenu.Trigger
                class={cn(buttonVariants({ variant: 'ghost', size: 'icon' }), 'text-fg-muted')}
                title="Settings"
                aria-label="Settings"
              >
                <Settings class="size-4" aria-hidden="true" />
              </DropdownMenu.Trigger>
              <DropdownMenu.Content align="end" sideOffset={4} class="min-w-64">
                <div
                  class="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-4 gap-y-2 py-1 pr-1 pl-2 text-sm whitespace-nowrap text-fg-muted"
                >
                  <span>Mode</span>
                  <ModeSwitch size="xs" />
                  <span>Density</span>
                  <RadioBar
                    aria-label="Density"
                    variant="soft"
                    size="xs"
                    class="w-full"
                    options={DENSITIES.map((level) => level.size)}
                    value={prefs.density}
                    onChange={(density) => themes.setDensity(density)}
                  />
                  <span>Drafts</span>
                  <RadioBar
                    aria-label="Drafts"
                    variant="soft"
                    size="xs"
                    class="w-full"
                    options={['Shown', 'Hidden']}
                    value={DocsNav.DRAFTS_SHOWN.get() ? 'Shown' : 'Hidden'}
                    onChange={(value) => DocsNav.DRAFTS_SHOWN.set(value === 'Shown')}
                  />
                  {#each ['light', 'dark'] as const as variant (variant)}
                    <span>{variant === 'light' ? 'Light theme' : 'Dark theme'}</span>
                    <Select
                      aria-label={variant === 'light' ? 'Light theme' : 'Dark theme'}
                      class="h-ui-xs text-sm ring-transparent"
                      align="end"
                      options={THEMES[variant].map((theme) => theme.id)}
                      value={prefs[variant]}
                      formatLabel={(id) => THEMES[variant].find((theme) => theme.id === id)?.name ?? id}
                      onChange={(id) => {
                        if (variant === 'light') themes.setLight(id as ThemeId);
                        else themes.setDark(id as ThemeId);
                        if (themes.resolvedMode !== variant) themes.setMode(variant);
                      }}
                    >
                      {#snippet trailing(id)}
                        <span class="flex gap-0.5 pl-2">
                          {#each THEMES[variant].find((theme) => theme.id === id)?.swatches[variant] ?? [] as color, index (index)}
                            <span class="size-3 rounded-full border border-line-faint" style:background={color}></span>
                          {/each}
                        </span>
                      {/snippet}
                    </Select>
                  {/each}
                </div>
              </DropdownMenu.Content>
            </DropdownMenu.Root>
          </div>
        </div>
      </div>
    </header>

    <div
      class="docs-body @min-docs-sidebar/docs:grid-cols-[var(--docs-sidebar-width)_minmax(0,1fr)] mx-auto grid max-w-(--docs-max-width) items-start"
    >
      <aside
        class="@min-docs-sidebar/docs:sticky @min-docs-sidebar/docs:flex top-app-bar hidden h-[calc(100dvh-var(--docs-app-bar-height))] flex-col border-r border-line-muted"
      >
        <DocsSidebar {docs} {place} stacked />
      </aside>

      <div
        bind:this={phoneBar}
        class="@min-docs-sidebar/docs:hidden sticky top-app-bar z-20 flex h-ui-md items-center gap-2 border-b border-line-muted bg-shell px-2"
      >
        <Popover.Root bind:open={pagesOpen}>
          <Popover.Trigger
            class={cn(buttonVariants({ variant: 'ghost', size: 'sm' }), 'min-w-0 gap-2.5 px-2 text-base font-normal')}
          >
            <span class="grid w-7 shrink-0 place-items-center">
              <PanelLeft class="size-4 text-fg-muted" aria-hidden="true" />
            </span>
            <span class="truncate">{title ?? 'Pages'}</span>
          </Popover.Trigger>
          <Popover.Content
            customAnchor={phoneBar}
            align="center"
            class="flex max-h-[calc(100dvh-var(--docs-app-bar-height)-var(--ui-md)-1rem)] w-[calc(var(--bits-popover-anchor-width)-1rem)] flex-col overflow-hidden p-0"
          >
            <DocsSidebar {docs} {place} />
          </Popover.Content>
        </Popover.Root>
        <span class="flex-1"></span>
        {#if outline.length > 1}
          <Popover.Root bind:open={outlineOpen}>
            <Popover.Trigger
              class={cn(
                buttonVariants({ variant: 'ghost', size: 'sm' }),
                'shrink-0 gap-0 pr-0 pl-2 font-normal text-fg-muted'
              )}
            >
              On this page<span class="grid w-[calc(var(--ui-md)-2px)] place-items-center"
                ><ChevronDown class="size-4" aria-hidden="true" /></span
              >
            </Popover.Trigger>
            <Popover.Content
              align="end"
              class="max-h-[calc(100dvh-var(--docs-app-bar-height)-var(--ui-md)-1rem)] w-64 overflow-y-auto p-1"
            >
              <nav aria-label="On this page" class="flex flex-col">
                {#each outline as heading (heading.id)}
                  <a
                    href="#{heading.id}"
                    onclick={() => (outlineOpen = false)}
                    class={cn(
                      'rounded-sm py-1.5 pr-2 text-sm text-fg-muted hover:bg-element-hover hover:text-fg',
                      heading.depth === 3 ? 'pl-5' : 'pl-2'
                    )}>{heading.outline ?? heading.text}</a
                  >
                {/each}
              </nav>
            </Popover.Content>
          </Popover.Root>
        {/if}
      </div>

      <main class="min-w-0 px-(--docs-gutter) pt-(--docs-top-gap)">
        <div class="flex h-ui-sm items-center gap-3 text-(length:--docs-small)">
          <Breadcrumb.Root>
            <Breadcrumb.List class="text-(length:--docs-small)">
              {#each crumbs as crumb, index (crumb.label)}
                {#if index > 0}
                  <Breadcrumb.Separator />
                {/if}
                <Breadcrumb.Item>
                  {#if crumb.route}
                    <Breadcrumb.Link href={resolve(crumb.route)}>{crumb.label}</Breadcrumb.Link>
                  {:else}
                    <span>{crumb.label}</span>
                  {/if}
                </Breadcrumb.Item>
              {/each}
            </Breadcrumb.List>
          </Breadcrumb.Root>
          {#if draft}
            <Badge tone="danger" class="ml-auto">Draft</Badge>
          {/if}
        </div>
        {@render children()}
      </main>
    </div>
  </div>
</Tooltip.Provider>

<Toaster position="top-center" />
