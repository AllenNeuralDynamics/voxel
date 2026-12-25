<script lang="ts">
  import { afterNavigate } from '$app/navigation';
  import { page } from '$app/state';
  import { runTitle } from '$lib/ui/acquisition';
  import AppBar from '$lib/ui/shell/app-bar/AppBar.svelte';
  import TabLinks from '$lib/ui/shell/app-bar/TabLinks.svelte';
  import StationMenu from '$lib/ui/shell/StationMenu.svelte';
  import { Breadcrumb, Button, DropdownMenu } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { ArrowLeft, Check, ChevronDown, Maximize2, Minimize2 } from '@voxel/kit/icons';

  import { RUNS } from '../navigation';
  import { useRuns } from '../runs.svelte';
  import type { RunPage } from './run.svelte';

  let { run }: { run?: RunPage } = $props();
  const runs = useRuns();
  const { wide, visible: listVisible } = $derived(runs);
  const record = $derived(run?.data?.record ?? runs.summary);
  const title = $derived(record ? runTitle(record) : 'Run');
  let heading: HTMLElement;
  export function focusHeading() {
    heading.focus({ preventScroll: true });
  }
  $effect(() => {
    if (wide && !listVisible) focusHeading();
  });
  afterNavigate(({ from }) => {
    if (!run || !from?.url || from.url.pathname === page.url.pathname) return;
    if (!wide || from.params?.runId === run.id) focusHeading();
  });

  const views = ['data', 'details', 'history', 'snapshot'] as const;
  const tabs = $derived(
    run
      ? views.map((view) => ({
          label: displayName(view),
          href: run.href(view)
        }))
      : []
  );
  const open = $derived(tabs[views.indexOf(run?.section ?? 'data')]);
</script>

<AppBar class="@container/record">
  {#snippet start()}
    <div class="flex min-w-0 items-center self-stretch">
      {#if !listVisible}
        <div class="flex shrink-0 items-center self-stretch @max-[40rem]/record:hidden">
          <div class="-ml-2 flex min-w-0 items-center self-stretch"><StationMenu /></div>
          <Breadcrumb.Root>
            <Breadcrumb.List class="gap-0 text-base">
              <Breadcrumb.Separator>/</Breadcrumb.Separator>
              <Breadcrumb.Item>
                {#if wide}
                  <button type="button" onclick={runs.back} class="px-1 text-fg-muted hover:text-fg hover:underline"
                    >{RUNS.label}</button
                  >
                {:else}
                  <Breadcrumb.Link href={runs.listHref} data-sveltekit-replacestate class="px-1 text-fg-muted"
                    >{RUNS.label}</Breadcrumb.Link
                  >
                {/if}
              </Breadcrumb.Item>
              <Breadcrumb.Separator>/</Breadcrumb.Separator>
            </Breadcrumb.List>
          </Breadcrumb.Root>
          <span class="w-1"></span>
        </div>
        <Button
          class="mr-1 -ml-1.5 @min-[40rem]/record:hidden"
          variant="quiet"
          size="icon-sm"
          aria-label="Back to runs"
          title="Back to runs"
          onclick={runs.back}><ArrowLeft aria-hidden="true" class="size-4" /></Button
        >
      {/if}
      <h1 bind:this={heading} tabindex="-1" class="min-w-0 flex-1 truncate text-base font-medium outline-none" {title}>
        {title}
      </h1>
    </div>
  {/snippet}
  {#snippet end()}
    {#if run && record}
      <TabLinks
        {tabs}
        {open}
        label="Run view"
        class="self-stretch overflow-visible border-b-0 @max-[32rem]/record:hidden"
      />
      <DropdownMenu.Root>
        <DropdownMenu.Trigger>
          {#snippet child({ props })}
            <Button
              {...props}
              variant="secondary"
              size="md"
              class="shrink-0 text-base @min-[32rem]/record:hidden"
              aria-label={open.label + ', run view'}
            >
              {open.label}<ChevronDown class="size-4" aria-hidden="true" />
            </Button>
          {/snippet}
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end" class="min-w-44">
          {#each tabs as tab (tab.href)}
            <DropdownMenu.Item>
              {#snippet child({ props })}
                <a {...props} href={tab.href} data-sveltekit-noscroll aria-current={tab === open ? 'page' : undefined}>
                  <span class="flex-1">{tab.label}</span>
                  {#if tab === open}<Check aria-hidden="true" />{/if}
                </a>
              {/snippet}
            </DropdownMenu.Item>
          {/each}
        </DropdownMenu.Content>
      </DropdownMenu.Root>
    {/if}
    {#if wide && !listVisible}
      <Button
        variant="secondary"
        size="icon"
        aria-label="Restore split view"
        title="Restore split view"
        onclick={runs.back}
      >
        <Minimize2 class="size-4" aria-hidden="true" />
      </Button>
    {:else if wide && run && record}
      <Button variant="secondary" size="icon" onclick={runs.expand} aria-label="View full page" title="View full page">
        <Maximize2 class="size-4" aria-hidden="true" />
      </Button>
    {/if}
  {/snippet}
</AppBar>
