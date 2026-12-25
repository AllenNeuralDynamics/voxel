<script lang="ts">
  import { onMount, type Snippet, tick } from 'svelte';

  import { Prefs } from '$lib/ui/prefs';
  import { Button, Select } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { ChevronRight } from '@voxel/kit/icons';

  import { useHub, useHubLayout } from './context';
  import type { Directory } from './list-navigation.svelte';
  import StatusBar from './StatusBar.svelte';

  let { label, list, children }: { label: string; list: Directory; children: Snippet } = $props();
  const hub = useHub();
  const layout = useHubLayout();
  // The Hub only needs a separate notice on pages without a visible directory.
  onMount(() => {
    layout.directory = list;
    return () => {
      layout.directory = undefined;
    };
  });

  const { hasPrevious, hasNext, pageNumber } = $derived(list);
  const page = $derived('Page ' + pageNumber);

  // The current button can disappear or become disabled while a page loads.
  let nav = $state<HTMLElement>();
  let pendingFocus = $state<HTMLButtonElement>();
  function turn(move: () => void) {
    const button = document.activeElement;
    if (button instanceof HTMLButtonElement && nav?.contains(button)) {
      pendingFocus = button;
      nav.focus({ preventScroll: true });
    }
    move();
  }

  $effect(() => {
    if (!pendingFocus || list.result.isPending) return;
    const button = pendingFocus;
    pendingFocus = undefined;
    // A cached page can replace its controls without a pending state.
    void tick().then(() => {
      if (!nav || document.activeElement !== nav) return;
      const target =
        button.isConnected && !button.disabled
          ? button
          : (nav.querySelector<HTMLButtonElement>('button:not(:disabled, [role=combobox])') ??
            nav.querySelector('button'));
      target?.focus({ preventScroll: true });
    });
  });
</script>

{#if list.visible}
  <StatusBar
    feed={hub.feed}
    of="hub"
    {children}
    class="gap-3 px-inset text-sm text-fg-muted tabular-nums @max-[40rem]/list:gap-1 @max-[40rem]/list:px-2"
  >
    {#snippet actions(notice)}
      <nav
        bind:this={nav}
        tabindex="-1"
        aria-label={label}
        class={cn(
          'relative ml-auto flex shrink-0 items-center gap-1 @max-[40rem]/list:gap-0',
          notice && '@max-[21rem]/list:hidden'
        )}
      >
        <Select
          aria-label="Rows per page"
          title="Rows per page"
          variant="plain"
          side="top"
          align="end"
          class={cn(
            'w-auto gap-1 text-sm text-fg-muted hover:text-fg',
            notice && (hasPrevious || hasNext) && '@max-[26rem]/list:hidden'
          )}
          options={Prefs.pageSizes}
          value={list.pageSize.get()}
          onChange={list.pageSize.set}
        >
          {#snippet trailing()}<span class="@max-[40rem]/list:hidden">per page</span>{/snippet}
        </Select>
        <span aria-live="polite" class="sr-only">{hasPrevious || hasNext ? page : ''}</span>
        {#if hasPrevious || hasNext}
          <Button
            size="icon-sm"
            variant="quiet"
            aria-label="Previous page"
            title="Previous page"
            disabled={!hasPrevious}
            onclick={() => turn(list.previousPage)}
          >
            <ChevronRight aria-hidden="true" class="size-4 rotate-180" />
          </Button>
          <Button
            size="sm"
            variant="quiet"
            class="min-w-ui-sm px-1 text-sm disabled:opacity-100"
            aria-label={hasPrevious ? page + ', return to first page' : page}
            title={hasPrevious ? 'Return to first page' : undefined}
            disabled={!hasPrevious}
            onclick={() => turn(list.firstPage)}
          >
            <span class="@max-[40rem]/list:hidden">Page</span>
            {pageNumber}
          </Button>
          <Button
            size="icon-sm"
            variant="quiet"
            aria-label="Next page"
            title="Next page"
            disabled={!hasNext}
            onclick={() => turn(list.nextPage)}
          >
            <ChevronRight aria-hidden="true" class="size-4" />
          </Button>
        {/if}
      </nav>
    {/snippet}
  </StatusBar>
{/if}
