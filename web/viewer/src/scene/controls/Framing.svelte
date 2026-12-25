<script lang="ts">
  import { Button } from '@voxel/kit';
  import { Focus } from '@voxel/kit/icons';

  import type { FitTarget } from '../camera/navigation';
  import { getViewer, type ViewerContext } from '../context';
  import Panel from './Panel.svelte';

  type Target = string | (FitTarget & { label: string });
  type Row = { label: string; shortcut?: string; disabled?: boolean; run(): void };

  let {
    fitGroups,
    actions = []
  }: {
    /** Ordered groups of layers or named items. Named items can be framed even when hidden. */
    fitGroups?: readonly { label: string; targets: readonly Target[] }[];
    /** Viewer-specific commands follow the standard framing actions. */
    actions?: readonly { label: string; disabled?: boolean; onclick(viewer: ViewerContext): void }[];
  } = $props();

  const viewer = getViewer();
  const commands = $derived.by(() => {
    const rows: Row[] = [{ label: 'Fit all', shortcut: 'H', disabled: !viewer.canFit, run: viewer.fit }];
    const current = viewer.fitTarget;
    if (current) rows.push({ ...current, shortcut: 'F' });
    for (const action of actions) {
      rows.push({ label: action.label, disabled: action.disabled, run: () => action.onclick(viewer) });
    }
    return rows;
  });

  function resolve(target: Target): Row[] {
    const fit = typeof target === 'string' ? { layerId: target } : target;
    const layer = viewer.layers.find((entry) => entry.id === fit.layerId);
    if (!layer?.label) return [];
    return [
      {
        label: typeof target === 'string' ? layer.label : target.label,
        disabled: !viewer.canFitTarget(fit),
        run: () => viewer.fit(fit)
      }
    ];
  }

  const groups = $derived(fitGroups ?? [{ label: 'Layers', targets: viewer.layers.map((layer) => layer.id) }]);

  function run(action: Row) {
    action.run();
    viewer.controls.openPanel = undefined;
    viewer.focus();
  }
</script>

{#snippet section(label: string, rows: Row[])}
  {#if rows.length}
    <ul class="grid gap-0.5" aria-label={label}>
      {#each rows as row}
        <li class="min-w-0">
          <Button
            variant="ghost"
            class="w-full min-w-0 text-left font-normal *:grow"
            disabled={row.disabled}
            aria-keyshortcuts={row.shortcut}
            onclick={() => run(row)}
          >
            <span class="mr-auto truncate">{row.label}</span>
            {#if row.shortcut}<kbd aria-hidden="true" class="shrink-0">{row.shortcut}</kbd>{/if}
          </Button>
        </li>
      {/each}
    </ul>
  {/if}
{/snippet}

<Panel label="Framing" icon={Focus} menu portal>
  {@render section('View actions', commands)}
  {#each groups as group}
    {@render section(group.label, group.targets.flatMap(resolve))}
  {/each}
</Panel>

<style>
  ul + ul {
    margin-top: 0.3rem;
    border-top: 1px solid var(--line-muted);
    padding-top: 0.4rem;
  }
  kbd {
    font: inherit;
    font-size: 0.86rem;
    color: var(--fg-muted);
  }
</style>
