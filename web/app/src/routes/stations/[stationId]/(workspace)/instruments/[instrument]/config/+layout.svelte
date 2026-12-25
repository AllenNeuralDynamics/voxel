<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import { page } from '$app/state';
  import type { InstrumentFiles } from '$lib/api/generated';
  import TabLinks from '$lib/ui/shell/app-bar/TabLinks.svelte';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import { Button } from '@voxel/kit';
  import { errorMessage } from '@voxel/kit/failures';
  import { RefreshCw } from '@voxel/kit/icons';

  import type { LayoutProps } from './$types';

  /** Each page sets its own app bar; a layout's bar would replace it. */
  let { children }: LayoutProps = $props();

  const TABS: { at: string; label: string; file: string; of?: keyof InstrumentFiles }[] = [
    { at: '', label: 'Rig config', file: 'rig.yaml', of: 'rig' },
    { at: '/state', label: 'Saved state', file: 'state.json', of: 'state' },
    { at: '/default', label: 'Default state', file: 'default.yaml', of: 'default' },
    { at: '/changes', label: 'Default → current', file: 'default.yaml → state.json' }
  ];

  const COUNT = 'ml-1.5 rounded-sm px-1.5 font-mono text-sm tabular-nums';

  const selection = useInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const open = $derived(TABS.find((tab) => page.route.id?.endsWith(`/config${tab.at}`)) ?? TABS[0]);
  const inspection = createQuery(() => selection.inspectionOptions);
  const tabs = $derived(TABS.map((tab) => ({ ...tab, href: selection.href(name, `config${tab.at}`) })));

  const changes = $derived(selection.canCompare ? (selection.instrument?.changes ?? 0) : 0);

  /** Several problems at 1 key count once. */
  function count(of: keyof InstrumentFiles): number {
    const at = selection.problems.filter((problem) => problem.loc[0] === of).map((problem) => problem.loc.join('/'));
    return new Set(at).size;
  }

  // With no `state.json` on disk, the state tab shows the default's content, so it names that file.
  const file = $derived(
    open.of === 'state' && inspection.data?.files.state.data === null && count('state') === 0
      ? 'default.yaml'
      : open.file
  );
</script>

<div class="flex h-full flex-col">
  <TabLinks {tabs} open={tabs[TABS.indexOf(open)]} label="Config" class="h-app-bar px-[calc(var(--inset)-0.8rem)]">
    {#snippet after(tab)}
      {#if !tab.of && changes > 0}
        <span class={[COUNT, 'bg-element-bg text-fg-muted']}>{changes}</span>
      {/if}
      {#if tab.of && count(tab.of) > 0}
        <span class={[COUNT, 'bg-danger-tint text-danger-fg']}>{count(tab.of)}</span>
      {/if}
    {/snippet}
    {#snippet end()}
      <span class="ml-auto min-w-0 self-center truncate pr-[0.8rem] pl-3 font-mono text-sm text-fg-muted">{file}</span>
      <Button
        size="sm"
        variant="ghost"
        aria-label="Refresh files"
        title="Refresh files"
        disabled={inspection.isFetching}
        onclick={() => inspection.refetch()}
      >
        <RefreshCw class="size-3.5" aria-hidden="true" />
      </Button>
    {/snippet}
  </TabLinks>
  <div class="flex min-h-0 flex-1 flex-col">
    {#if inspection.isError && open.of}
      <h1 class="sr-only">Config</h1>
      <p class="page-body text-sm text-fg-muted">
        {selection.missing ? 'Instrument folder not found' : errorMessage(inspection.error)}
      </p>
    {:else}
      {@render children()}
    {/if}
  </div>
</div>
