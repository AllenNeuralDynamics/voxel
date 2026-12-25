<script lang="ts">
  import { afterNavigate } from '$app/navigation';
  import AppBar from '$lib/ui/shell/app-bar/AppBar.svelte';
  import StationMenu from '$lib/ui/shell/StationMenu.svelte';
  import { Breadcrumb, Button } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { PanelLeft } from '@voxel/kit/icons';
  import { createPaneSize, layoutPrefs, Pane, PaneDivider, PaneGroup } from '@voxel/kit/pane';

  import type { LayoutProps } from './$types';
  import { provideSamples, SampleDirectory, sidebar } from './directory.svelte';
  import { SAMPLES } from './navigation';
  import SampleActions from './SampleActions.svelte';
  import SampleDialog from './SampleDialog.svelte';
  import SampleList from './SampleList.svelte';

  let { children }: LayoutProps = $props();
  const directory = provideSamples(new SampleDirectory());
  const { docked, visible, overlay, selected, wide } = $derived(directory);
  const sidebarId = $props.id();
  let frame = $state<HTMLElement | null>(null);
  const key = 'samples-directory';
  const size = createPaneSize(() => frame, {
    min: sidebar.min,
    max: sidebar.max,
    default: sidebar.default,
    persist: key
  });
  const notebook = createPaneSize(() => frame, { min: sidebar.notebookMin });
  const listOnly = $derived(!wide && !selected);
  const title = $derived(selected ? directory.record.data?.name || directory.summary?.name || 'Sample' : SAMPLES.label);
  const archived = $derived(!!directory.record.data?.archived_at);
  const toggleLabel = $derived(visible ? 'Hide sample directory' : 'Show sample directory');
  let list: SampleList;
  let heading: HTMLElement;

  function openDirectory() {
    if (visible) list.focusList();
    else directory.show();
  }

  // Focus the notebook when navigating from lineage or leaving a hidden row.
  afterNavigate(({ from }) => {
    if (
      selected &&
      from?.params?.sampleId &&
      from.params.sampleId !== selected &&
      !document.activeElement?.closest('[data-list-row]')
    )
      heading.focus({ preventScroll: true });
  });
  $effect(() => {
    if (
      !visible &&
      (!document.activeElement ||
        document.activeElement === document.body ||
        document.activeElement.closest('[data-list-row]'))
    )
      heading.focus({ preventScroll: true });
  });
</script>

<div class="@container/samples flex h-full min-w-0 flex-col">
  <AppBar class="@max-[26rem]/samples:px-2 @max-[22rem]/samples:gap-1">
    {#snippet start()}
      <div class="-ml-2 flex min-w-0 items-center self-stretch">
        <div class="flex shrink-0 self-stretch"><StationMenu /></div>
        <Breadcrumb.Root class="flex min-w-0">
          <Breadcrumb.List class="gap-0 text-base">
            <Breadcrumb.Separator>/</Breadcrumb.Separator>
            {#if selected}
              <Breadcrumb.Item class="shrink-0">
                <button
                  type="button"
                  class="px-1 hover:text-fg hover:underline"
                  aria-controls={sidebarId}
                  onclick={openDirectory}>{SAMPLES.label}</button
                >
              </Breadcrumb.Item>
              <Breadcrumb.Separator>/</Breadcrumb.Separator>
            {/if}
            <Breadcrumb.Item class="flex-col items-start gap-0">
              <h1
                bind:this={heading}
                tabindex="-1"
                class="max-w-full truncate px-1 font-medium text-fg outline-none"
                aria-current="page"
                {title}
              >
                {title}
              </h1>
              {#if archived}<span class="px-1 text-xs @min-[26rem]/samples:hidden">Archived</span>{/if}
            </Breadcrumb.Item>
          </Breadcrumb.List>
        </Breadcrumb.Root>
      </div>
    {/snippet}
    {#snippet end()}
      {#if archived}<span class="shrink-0 text-sm text-fg-muted @max-[26rem]/samples:hidden">Archived</span>{/if}
      <SampleActions sample={directory.record.data} />
      {#if selected}
        <Button
          size="icon"
          variant="secondary"
          aria-label={toggleLabel}
          title={toggleLabel}
          aria-expanded={visible}
          aria-controls={sidebarId}
          onclick={visible ? directory.hide : directory.show}
        >
          <PanelLeft aria-hidden="true" class="size-4" />
        </Button>
      {/if}
    {/snippet}
  </AppBar>
  {#if directory.dialog}
    <SampleDialog action={directory.dialog} />
  {/if}
  <div
    class="relative min-h-0 min-w-0 flex-1 overflow-hidden"
    bind:clientWidth={directory.width}
    style:--drawer-width={(size.saved ?? sidebar.default) + 'rem'}
  >
    <span class="invisible absolute w-[1rem]" bind:clientWidth={directory.rem}></span>
    {#if overlay}
      <button
        type="button"
        aria-label="Dismiss sample directory"
        tabindex="-1"
        class="absolute inset-0 z-20 bg-black/25"
        onclick={directory.hide}
      ></button>
    {/if}
    <PaneGroup direction="horizontal" bind:ref={frame}>
      <Pane
        id={sidebarId}
        order={1}
        {...docked ? size : { defaultSize: listOnly ? 100 : 0 }}
        class={cn(
          'min-w-0 bg-pane',
          overlay && 'absolute inset-y-0 left-0 z-30 w-full max-w-(--drawer-width) border-r shadow-lg'
        )}
        inert={!visible}
        aria-hidden={!visible}
      >
        <SampleList bind:this={list} />
      </Pane>
      {#if docked}
        <PaneDivider ondblclick={() => layoutPrefs.pref('pane:' + key, {}).reset()} />
      {/if}
      <Pane
        id="samples-notebook"
        order={2}
        {...docked ? notebook : { defaultSize: listOnly ? 0 : 100 }}
        class="flex min-w-0 flex-col bg-pane"
        inert={listOnly || overlay}
        aria-hidden={listOnly || overlay}
        data-sveltekit-noscroll
      >
        {#key selected}
          {@render children()}
        {/key}
      </Pane>
    </PaneGroup>
  </div>
</div>
