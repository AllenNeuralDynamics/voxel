<script lang="ts">
  import { page } from '$app/state';
  import { Button, CopyButton, DropdownMenu } from '@voxel/kit';
  import { Check, ChevronDown, List } from '@voxel/kit/icons';

  import { useRun } from '../run.svelte';
  import type { LayoutProps } from './$types';

  let { children }: LayoutProps = $props();
  const run = useRun();
  type Item = { label: string; href: string; count?: number };
  const instrument = $derived({ label: 'Instrument', href: run.href('snapshot') });
  const groups: { title: string; column?: string; items: Item[] }[] = $derived([
    { title: '', items: [instrument] },
    {
      title: 'Profiles',
      column: 'Volumes',
      items: [...run.acquisition.profiles].map(([id, profile]) => ({
        label: run.profileLabel(id),
        href: run.href({ profile: id }),
        count: profile.volumes.length
      }))
    },
    {
      title: 'Source records',
      items: [
        { label: 'Rig configuration', href: run.href('configuration') },
        { label: 'Saved state', href: run.href('state') }
      ]
    }
  ]);
  const href = $derived(run.href(run.destination));
  const current: Item = $derived(
    groups.flatMap((group) => group.items).find((item) => item.href === href) ?? instrument
  );
  const title = $derived(current === instrument ? run.stationName + ' / ' + run.instrumentName : current.label);
  const source = $derived(
    run.destination === 'configuration'
      ? run.acquisition.record.instrument_config
      : run.destination === 'state'
        ? run.acquisition.record.instrument_state
        : null
  );

  function volumeCount(n: number) {
    return n.toLocaleString() + (n === 1 ? ' planned volume' : ' planned volumes');
  }
</script>

{#snippet label(item: Item)}
  <span class="min-w-0 flex-1 truncate" title={item.label}>{item.label}</span>
  {#if item.count !== undefined}
    <span class="text-sm text-fg-muted tabular-nums" title={volumeCount(item.count)}>
      {item.count.toLocaleString()}<span class="sr-only">{item.count === 1 ? ' volume' : ' volumes'}</span>
    </span>
  {/if}
{/snippet}

<div class="grid h-full min-w-0 grid-cols-1 grid-rows-[minmax(0,1fr)] @min-[60rem]/run:grid-cols-[14rem_minmax(0,1fr)]">
  <nav
    aria-label="Snapshot"
    class="hidden overflow-y-auto border-r border-line bg-tint px-2 pt-[calc((var(--app-bar-height)-var(--ui-md))/2)] pb-3 @min-[60rem]/run:block"
  >
    {#each groups as group (group.title)}
      {#if group.title}
        <h3 class="mt-5 mb-1 flex items-center justify-between gap-2 px-2.5 text-sm font-medium text-fg-muted">
          {group.title}
          {#if group.column && group.items.length}<span class="font-normal">{group.column}</span>{/if}
        </h3>
      {/if}
      <ul aria-label={group.title || undefined} class="grid grid-cols-1 gap-0.5">
        {#each group.items as item (item.href)}
          <li>
            <a
              href={item.href}
              aria-current={item === current ? 'page' : undefined}
              class="relative flex h-ui-md min-w-0 items-center gap-2 rounded-md px-2.5 hover:bg-element-hover aria-[current=page]:bg-element-selected aria-[current=page]:font-medium"
            >
              {@render label(item)}
            </a>
          </li>
        {:else}
          <li class="px-2.5 py-1.5 text-sm text-fg-muted">No saved profiles</li>
        {/each}
      </ul>
    {/each}
  </nav>
  <article class="flex min-h-0 min-w-0 flex-col" aria-label={current.label}>
    <header
      class="flex h-app-bar shrink-0 items-center gap-3 border-b border-line-muted px-inset @min-[60rem]/run:px-6"
    >
      <h2 class="hidden min-w-0 truncate font-medium @min-[60rem]/run:block" {title}>{title}</h2>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger>
          {#snippet child({ props })}
            <Button
              {...props}
              size="sm"
              variant="secondary"
              class="min-w-0 text-base @min-[60rem]/run:hidden"
              aria-label={current.label + ', snapshot navigation'}
            >
              <List class="size-4 shrink-0" aria-hidden="true" />
              <span class="truncate">{current.label}</span>
              <ChevronDown aria-hidden="true" class="size-4 shrink-0 text-fg-muted" />
            </Button>
          {/snippet}
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="start" sideOffset={6} class="w-64 max-w-[calc(100vw-2rem)]">
          {#each groups as group (group.title)}
            {#if group.title}<DropdownMenu.Separator />{/if}
            <DropdownMenu.Group>
              {#if group.title}
                <DropdownMenu.GroupHeading class="flex justify-between text-sm font-medium text-fg-muted">
                  {group.title}
                  {#if group.column && group.items.length}<span class="font-normal">{group.column}</span>{/if}
                </DropdownMenu.GroupHeading>
              {/if}
              {#each group.items as item (item.href)}
                <DropdownMenu.Item>
                  {#snippet child({ props })}
                    <a
                      {...props}
                      href={item.href}
                      aria-current={item === current ? 'page' : undefined}
                      data-sveltekit-noscroll
                    >
                      <span class="w-4 shrink-0"
                        >{#if item === current}<Check aria-hidden="true" class="size-4" />{/if}</span
                      >
                      {@render label(item)}
                    </a>
                  {/snippet}
                </DropdownMenu.Item>
              {:else}
                <DropdownMenu.Item disabled>No saved profiles</DropdownMenu.Item>
              {/each}
            </DropdownMenu.Group>
          {/each}
        </DropdownMenu.Content>
      </DropdownMenu.Root>
      {#if current.count !== undefined}
        <span class="ml-auto text-right text-sm text-fg-muted tabular-nums">{volumeCount(current.count)}</span>
      {:else if source}
        <CopyButton
          class="ml-auto"
          label={'Copy ' + current.label.toLowerCase()}
          text={JSON.stringify(source, null, 2)}
        />
      {:else}
        <span class="ml-auto text-right text-sm text-fg-muted">Saved at start</span>
      {/if}
    </header>
    {#key page.url.pathname}
      <div class="min-h-0 flex-1 overflow-auto p-inset @min-[60rem]/run:px-6 @min-[60rem]/run:py-5">
        <div class="@container/snapshot mx-auto max-w-[76rem]">{@render children()}</div>
      </div>
    {/key}
  </article>
</div>
