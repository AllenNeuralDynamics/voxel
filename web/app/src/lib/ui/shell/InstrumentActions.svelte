<script lang="ts">
  import { LEVEL_ICONS } from '$lib/ui/levels';
  import type { LiveDock } from '$lib/ui/live/live-dock.svelte';
  import LiveActions from '$lib/ui/live/LiveActions.svelte';
  import { useStation } from '$lib/ui/shell/context';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import { Button } from '@voxel/kit';

  // What the bar offers for the selected instrument. Closed: the problems of its files, by level, and Open; an open
  // instrument shows its live issues below instead. Open: its profile and Start or Stop, unless the live pane holds
  // them, since they show once in a window.
  let { live }: { live: LiveDock } = $props();

  const station = useStation();
  const selection = useInstrumentSelection();
  const closed = $derived(
    selection.selected && selection.selected !== station.session?.instrument.name ? selection.selected : null
  );
  const found = $derived(closed ? selection.problems : []);
  const errors = $derived(found.filter((problem) => problem.level !== 'warning').length);
  const fatal = $derived(found.filter((problem) => problem.level === 'fatal').length);
  const warnings = $derived(found.length - errors);
  const faulted = $derived(station.status === 'faulted');
  const plural = (n: number, word: string): string => `${n} ${word}${n === 1 ? '' : 's'}`;
</script>

{#if closed}
  {#each [['fatal', fatal, 'fatal problem'], ['error', errors - fatal, 'error']] as const as [level, count, word] (level)}
    {#if count > 0}
      {@const Icon = LEVEL_ICONS[level]}
      <a
        class="relative flex h-ui-xs shrink-0 items-center gap-1 rounded-sm bg-danger-tint px-1.5 text-sm text-danger-fg tabular-nums hover:underline"
        href={selection.problemsHref(closed)}
        title="{plural(count, word)} in the files"
        ><Icon class="size-3" aria-hidden="true" />{count}<span class="sr-only">
          {plural(count, word).slice(String(count).length)}</span
        ></a
      >
    {/if}
  {/each}
  {#if warnings > 0}
    <a
      class="relative flex h-ui-xs shrink-0 items-center gap-1 rounded-sm bg-warning-tint px-1.5 text-sm text-warning-fg tabular-nums hover:underline"
      href={selection.problemsHref(closed)}
      title="{plural(warnings, 'warning')} in the files"
      ><LEVEL_ICONS.warning class="size-3" aria-hidden="true" />{warnings}<span class="sr-only">
        {warnings === 1 ? 'warning' : 'warnings'}</span
      ></a
    >
  {/if}
  {#if selection.running}<span class="shrink-0 text-sm whitespace-nowrap text-fg-muted">Acquisition running</span>{/if}
  <!-- The wrapper holds the tooltip, since a disabled button shows none in some browsers. -->
  <span
    class="inline-flex shrink-0"
    title={faulted
      ? 'Cannot open: the station is faulted'
      : fatal > 0
        ? `Cannot open: ${plural(fatal, 'fatal problem')}`
        : undefined}
  >
    <Button
      size="sm"
      class="shrink-0"
      disabled={!selection.inspection.data ||
        selection.inspection.isError ||
        faulted ||
        fatal > 0 ||
        station.status === 'opening' ||
        selection.running}
      onclick={() => selection.askToOpen(closed)}>{station.status === 'opening' ? 'Opening…' : 'Open'}</Button
    >
  </span>
{:else if !live.docked}
  <LiveActions />
{/if}
