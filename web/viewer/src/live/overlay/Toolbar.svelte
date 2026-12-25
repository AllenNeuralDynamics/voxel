<script lang="ts">
  import { type Snippet } from 'svelte';

  import { Button, Popover } from '@voxel/kit';
  import { ChevronDown, Hand, Ruler, Scan } from '@voxel/kit/icons';

  import ToolbarAction from '../../controls/ToolbarAction.svelte';
  import * as Overlay from '../../overlay';
  import { getViewer } from '../context';
  import Display from '../controls/Display.svelte';
  import { columnOptions } from '../controls/settings.svelte';
  import { toolKeys } from '../inspection';

  let {
    children,
    edge = 'top',
    align = 'start',
    ...item
  }: Overlay.IntrinsicItemProps & { children?: Snippet } = $props();
  const viewer = getViewer();
  const plane = $derived(viewer.plane);
  const current = $derived(viewer.active);
  const ratio = $derived(current?.magnification);
  const count = $derived(viewer.panels.size);
  let zoomOpen = $state(false);
  let layoutOpen = $state(false);
  const modes = ['overlay', 'split'] as const;
  const label = { overlay: 'Overlay', split: 'Split' };
  const columns = $derived(columnOptions.filter((n) => n === 'auto' || n <= count));
  const selected = $derived(plane.columns === 'auto' ? 'auto' : Math.min(plane.columns, count));
</script>

<Overlay.Item id="toolbar" label="toolbar" {edge} {align} {...item}>
  <div class="tools" role="group" aria-label="Live image controls">
    <div class="group frame-overlay">
      <Display />
      {@render children?.()}
    </div>
    <div class="group frame-overlay" role="group" aria-label="Inspection tool">
      <ToolbarAction
        label="Pan"
        icon={Hand}
        shortcut={toolKeys.pan}
        active={plane.tool === 'pan'}
        onclick={() => (plane.tool = 'pan')}
      />
      <ToolbarAction
        label="Measure distance"
        icon={Ruler}
        shortcut={toolKeys.measure}
        active={plane.tool === 'measure'}
        onclick={() => (plane.tool = 'measure')}
      />
    </div>
    <div class="group frame-overlay">
      <Popover.Root bind:open={zoomOpen}>
        <Popover.Trigger
          aria-label="Zoom and fit"
          title="Zoom and fit"
          disabled={!current}
          class="flex h-(--live-action) w-17 items-center justify-center gap-1.5 rounded-sm text-sm font-medium text-fg tabular-nums hover:bg-element-hover aria-expanded:bg-element-selected"
        >
          <Scan class="size-4" aria-hidden="true" />
          {ratio ? Math.round(ratio * 100) + '%' : 'Fit'}
        </Popover.Trigger>
        <Popover.Content
          aria-label="Zoom and fit"
          align="start"
          sideOffset={8}
          class="grid w-48 gap-0.5 frame-overlay! p-1"
        >
          <Button
            variant="quiet"
            class="justify-between text-sm text-fg"
            onclick={() => {
              plane.fit();
              zoomOpen = false;
            }}
          >
            Fit to view
            {#if ratio && current}<span class="text-fg-muted tabular-nums"
                >{Math.round((100 * ratio) / plane.zoom)}%</span
              >{/if}
          </Button>
          {#if current && ratio}
            {@const panel = current}
            {@const scale = ratio}
            {#each [100, 150, 200, 400, 800] as value (value)}
              {#if value === 100 || value / 100 >= scale / plane.zoom}
                <Button
                  variant="quiet"
                  class="justify-between text-sm text-fg tabular-nums"
                  aria-pressed={Math.round(scale * 100) === value}
                  onclick={() => {
                    panel.zoomBy(value / (100 * scale));
                    zoomOpen = false;
                  }}
                >
                  {#if value === 100}<span>Actual pixels</span>{/if}
                  <span class="ml-auto">{value}%</span>
                </Button>
              {/if}
            {/each}
          {/if}
        </Popover.Content>
      </Popover.Root>
    </div>
    <div class="group frame-overlay" role="group" aria-label="Image layout">
      <Popover.Root bind:open={layoutOpen}>
        <Popover.Trigger
          class="flex h-(--live-action) w-[5.5rem] items-center gap-1 rounded-sm px-1.5 text-sm font-medium text-fg hover:bg-element-hover aria-expanded:bg-element-selected"
          aria-label="{label[plane.layout]} image layout"
        >
          <span class="flex-1">{label[plane.layout]}</span>
          <ChevronDown class="size-3 shrink-0 text-fg-muted" aria-hidden="true" />
        </Popover.Trigger>
        <Popover.Content
          aria-label="Image layout"
          align="start"
          sideOffset={8}
          class="grid w-44 gap-0.5 frame-overlay! p-1"
        >
          {#each modes as mode (mode)}
            <Button
              variant="quiet"
              class="justify-start text-sm text-fg"
              aria-pressed={plane.layout === mode}
              onclick={() => {
                plane.layout = mode;
                layoutOpen = false;
              }}>{label[mode]}</Button
            >
          {/each}
          {#if count > 1}
            <div class="mx-1 mt-1 border-t border-line-muted px-0.5 pt-2 pb-1 text-sm text-fg-muted">Arrangement</div>
            {#each columns as n (n)}
              <Button
                variant="quiet"
                class="justify-start gap-3 text-sm text-fg"
                aria-pressed={selected === n}
                onclick={() => {
                  plane.columns = n;
                  layoutOpen = false;
                }}
              >
                {#if n === 'auto'}
                  Auto
                {:else}
                  <span aria-hidden="true" class="grid h-4 w-6 gap-0.5" style:grid-template-columns="repeat({n},1fr)">
                    {#each Array(Math.min(count, 4)) as _, index (index)}
                      <span class="rounded-[1px] bg-fg-muted"></span>
                    {/each}
                  </span>
                  {n === 1 ? 'Stacked' : n === count ? 'Side by side' : n + ' columns'}
                {/if}
              </Button>
            {/each}
          {/if}
        </Popover.Content>
      </Popover.Root>
    </div>
  </div>
</Overlay.Item>

<style>
  .tools {
    --action: var(--live-action);
    display: flex;
    flex-wrap: wrap;
    justify-content: var(--overlay-x);
    gap: calc(1.5 * var(--spacing));
    pointer-events: none;
  }
  .group {
    display: flex;
    align-items: center;
    gap: 2px;
    height: var(--ui-md);
    padding: calc(var(--spacing) / 2);
    pointer-events: auto;
  }
</style>
