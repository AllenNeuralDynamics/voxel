<script lang="ts">
  import type { Snippet } from 'svelte';

  import { Button, Popover, RadioBar, Switch } from '@voxel/kit';
  import { Settings } from '@voxel/kit/icons';

  import { gizmoStyles } from '../../controls/gizmo/geometry';
  import { getViewer } from '../context';
  import { paletteModes, styleLabel } from './settings.svelte';

  let { children }: { children?: Snippet } = $props();
  const viewer = getViewer();
  const display = $derived(viewer.plane.display);
  const paletteLabels = { compact: 'Strip', standard: 'Full' };
  const overlays = [
    ['scale', 'Scale bar'],
    ['coordinates', 'Coordinates'],
    ['navigator', 'Navigator']
  ] as const;
</script>

<Popover.Root>
  <Popover.Trigger>
    {#snippet child({ props })}
      <Button
        {...props}
        size="icon"
        variant="quiet"
        class="h-(--live-action) w-(--live-action) rounded-sm text-fg aria-expanded:bg-element-selected"
        aria-label="Display settings"
        title="Display settings"><Settings class="size-4" aria-hidden="true" /></Button
      >
    {/snippet}
  </Popover.Trigger>
  <Popover.Content
    align="start"
    sideOffset={8}
    aria-label="Display settings"
    class="grid max-h-(--bits-popover-content-available-height) w-60 gap-1.5 overflow-y-auto frame-overlay! p-2.5 text-sm text-fg"
  >
    {#each overlays as [key, label] (key)}
      {#if viewer.mounted.has(key) && ((key !== 'scale' && key !== 'coordinates') || viewer.plane.calibrated)}
        <div class="flex h-ui-sm items-center justify-between gap-4">
          <span>{label}</span>
          <Switch aria-label={label} value={display[key]} onChange={(value) => (display[key] = value)} />
        </div>
      {/if}
    {/each}
    {#if viewer.mounted.has('palette') || viewer.mounted.has('gizmo')}
      <div class="grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-1.5">
        {#if viewer.mounted.has('palette')}
          <span>Channels</span>
          <RadioBar
            aria-label="Channels"
            size="xs"
            options={paletteModes}
            value={display.palette.get()}
            display={(mode) => paletteLabels[mode]}
            onChange={display.palette.set}
          />
        {/if}
        {#if viewer.mounted.has('gizmo')}
          <span>Gizmo</span>
          <RadioBar
            aria-label="Gizmo"
            size="xs"
            options={gizmoStyles}
            value={display.gizmo.get()}
            display={styleLabel}
            onChange={display.gizmo.set}
          />
        {/if}
      </div>
    {/if}
    {@render children?.()}
  </Popover.Content>
</Popover.Root>
