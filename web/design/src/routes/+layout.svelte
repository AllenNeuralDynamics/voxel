<script lang="ts">
  import './layout.css';
  // Applies the saved theme before any page renders.
  import '@voxel/kit/style';

  import { onNavigate } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import { GROUPS, PAGES } from '$lib/nav';
  import VoxelLogo from '$lib/VoxelLogo.svelte';
  import { Toaster, Tooltip } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { AppearanceMenu, ThemePicker } from '@voxel/kit/style';

  let { children } = $props();

  const CARD = 'rounded-lg bg-shell shadow-(--raised-shadow)';

  const current = $derived(PAGES.find((item) => item.route === page.route.id));

  /** Scrolls the page list, and only the list, so a hidden row of the open page shows in its middle. */
  function showCurrentRow(nav: HTMLElement): void {
    if (!current) return;
    const row = nav.querySelector(`a[href="${resolve(current.route)}"]`);
    if (!row) return;
    const list = nav.getBoundingClientRect();
    const box = row.getBoundingClientRect();
    if (box.top >= list.top && box.bottom <= list.bottom) return;
    nav.scrollTop += box.top - list.top - (list.height - box.height) / 2;
  }

  onNavigate((navigation) => {
    if (!document.startViewTransition || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    return new Promise((done) => {
      document.startViewTransition(async () => {
        done();
        await navigation.complete;
      });
    });
  });
</script>

<svelte:head><title>{current ? `${current.label} · Voxel Design` : 'Voxel Design'}</title></svelte:head>

<Tooltip.Provider delayDuration={300}>
  <div class="min-h-screen bg-pane text-fg">
    <div class="mx-auto max-w-[110rem] px-4">
      <header class="sticky top-0 z-30 flex h-app-bar items-center gap-3 bg-pane">
        <a
          href={resolve('/')}
          class="flex items-center gap-2.5 rounded-md text-2xl font-semibold focus-visible:outline-2 focus-visible:outline-focus"
        >
          <VoxelLogo class="size-7 shrink-0" />Voxel Design
        </a>
        <span class="flex-1"></span>
        <AppearanceMenu />
      </header>

      <div class="grid items-start gap-4 pt-3 pb-8 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <aside
          class="flex min-h-0 flex-col gap-4 lg:sticky lg:top-[calc(var(--app-bar-height)+var(--spacing)*3)] lg:max-h-[calc(100dvh-var(--app-bar-height)-var(--spacing)*11)]"
        >
          <section class={cn(CARD, 'flex shrink-0 flex-col gap-4 p-4')} aria-labelledby="appearance-heading">
            <h2 id="appearance-heading" class="text-base font-medium text-fg">Appearance</h2>
            <ThemePicker />
          </section>

          <nav {@attach showCurrentRow} aria-label="Pages" class={cn(CARD, 'min-h-0 flex-1 overflow-y-auto p-1.5')}>
            {#each GROUPS as group, index (group.label)}
              {#if group.pages.length}
                <h2
                  class={cn(
                    'px-2.5 pb-1 text-sm text-fg-muted',
                    index > 0 ? 'mt-1.5 border-t border-line-faint pt-2.5' : 'pt-1'
                  )}
                >
                  {group.label}
                </h2>
                <ul class="flex flex-col">
                  {#each group.pages as item (item.route)}
                    {@const selected = item.route === page.route.id}
                    <li>
                      <a
                        href={resolve(item.route)}
                        class={cn(
                          'relative flex h-ui-sm items-center rounded-md px-2.5 text-base transition-colors focus-visible:outline-2 focus-visible:outline-focus',
                          selected
                            ? 'font-medium text-fg before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full before:bg-current'
                            : 'text-fg-muted hover:bg-element-hover hover:text-fg'
                        )}
                        aria-current={selected ? 'page' : undefined}>{item.label}</a
                      >
                    </li>
                  {/each}
                </ul>
              {/if}
            {/each}
          </nav>
        </aside>

        <main class={cn(CARD, 'min-w-0 px-5')}>
          {@render children()}
        </main>
      </div>
    </div>
  </div>
</Tooltip.Provider>

<Toaster position="top-center" />
