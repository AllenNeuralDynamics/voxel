<script lang="ts">
  import { SpimSession } from '$lib/models/instrument/spim.svelte';
  import type { LiveDock } from '$lib/ui/live/live-dock.svelte';
  import { useStation } from '$lib/ui/shell/context';
  import InstrumentActions from '$lib/ui/shell/InstrumentActions.svelte';
  import InstrumentMenu from '$lib/ui/shell/InstrumentMenu.svelte';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import StationMenu from '$lib/ui/shell/StationMenu.svelte';
  import { shortcutText } from '$lib/ui/shortcuts';
  import { DropdownMenu } from '@voxel/kit';
  import { Redo, Undo } from '@voxel/kit/icons';

  import type { AppBarContent } from './app-bar.svelte';
  import AppBar from './AppBar.svelte';

  let { content, live }: { content: AppBarContent; live: LiveDock } = $props();
  const station = useStation();
  const selection = useInstrumentSelection();
  const history = $derived(station.session?.history);
  // A run locks the state, so undo and redo wait for it.
  const running = $derived(station.sessionOf(SpimSession)?.acquisition !== undefined);
</script>

{#snippet historyBar()}
  <div
    class="flex h-ui-md shrink-0 items-stretch overflow-hidden rounded-sm border border-control-line bg-element-bg"
    role="group"
    aria-label="Undo and redo"
  >
    <button
      type="button"
      class="grid w-[2.75rem] cursor-pointer place-items-center text-fg-muted hover:bg-element-hover hover:text-fg disabled:pointer-events-none disabled:opacity-40"
      title={`${history?.undo_label ? `Undo: ${history.undo_label}` : 'Nothing to undo'} (${shortcutText('undo')})`}
      aria-label="Undo"
      disabled={running || !history?.undo_label}
      onclick={() => station.session?.undo()}
    >
      <Undo class="size-4" aria-hidden="true" />
    </button>
    <button
      type="button"
      class="grid w-[2.75rem] cursor-pointer place-items-center text-fg-muted hover:bg-element-hover hover:text-fg disabled:pointer-events-none disabled:opacity-40"
      title={`${history?.redo_label ? `Redo: ${history.redo_label}` : 'Nothing to redo'} (${shortcutText('redo')})`}
      aria-label="Redo"
      disabled={running || !history?.redo_label}
      onclick={() => station.session?.redo()}
    >
      <Redo class="size-4" aria-hidden="true" />
    </button>
  </div>
{/snippet}

{#snippet historyMenu()}
  <DropdownMenu.Item disabled={running || !history?.undo_label} onclick={() => station.session?.undo()}>
    <Undo class="size-4" aria-hidden="true" />
    <span class="min-w-0 flex-1 truncate">{history?.undo_label ? `Undo: ${history.undo_label}` : 'Undo'}</span>
    <DropdownMenu.Shortcut>{shortcutText('undo')}</DropdownMenu.Shortcut>
  </DropdownMenu.Item>
  <DropdownMenu.Item disabled={running || !history?.redo_label} onclick={() => station.session?.redo()}>
    <Redo class="size-4" aria-hidden="true" />
    <span class="min-w-0 flex-1 truncate">{history?.redo_label ? `Redo: ${history.redo_label}` : 'Redo'}</span>
    <DropdownMenu.Shortcut>{shortcutText('redo')}</DropdownMenu.Shortcut>
  </DropdownMenu.Item>
{/snippet}

<AppBar {content} overflowFirst={station.session ? { bar: historyBar, menu: historyMenu } : undefined}>
  {#snippet start()}
    <div class="-ml-2 flex min-w-0 items-center self-stretch">
      <StationMenu {station} />
      <span class="shrink-0 text-fg-faint" aria-hidden="true">/</span>
      <InstrumentMenu {station} {selection} />
    </div>
  {/snippet}
  {#snippet end()}<InstrumentActions {live} />{/snippet}
</AppBar>
