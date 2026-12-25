<script lang="ts">
  import { Button, DropdownMenu, RadioBar, Slider, Switch } from '@voxel/kit';
  import { ChevronDown, Settings, Fullscreen, Minimize2 } from '@voxel/kit/icons';

  import { gizmoStyles } from '../../controls/gizmo/geometry';
  import { toolKeys } from '../camera/navigation';
  import { orientationRows } from '../camera/orientations';
  import { getViewer } from '../context';
  import { backgrounds } from './display.svelte';
  import Panel from './Panel.svelte';

  const viewer = getViewer();
  let tab = $state<'Display' | 'Navigation'>('Display');
  const options = $derived(viewer.view.display);
  const mounted = viewer.controls.mounted;
  const backgroundLabels = { default: 'Default', theme: 'Theme', black: 'Black' };
  const canOrbit = $derived(viewer.tools.includes('orbit'));
  const shortcuts = $derived([
    ...(viewer.tools.length > 1 && viewer.tools.includes('pan') ? [['Pan tool', toolKeys.pan]] : []),
    ...(viewer.tools.length > 1 && canOrbit ? [['Orbit tool', toolKeys.orbit]] : []),
    ...(viewer.tool === 'orbit' ? [['Orbit', 'Drag / arrows']] : []),
    ...(viewer.tools.includes('pan')
      ? [
          [
            'Pan',
            viewer.tool === 'orbit' ? 'Shift + drag / arrows' : viewer.tool === 'pan' ? 'Drag / arrows' : 'Arrows'
          ],
          ['Temporary pan', 'Space + drag / middle drag']
        ]
      : []),
    ['Zoom', 'Scroll / pinch / − / +'],
    ['Fit all', 'H'],
    ...(viewer.fitTarget ? [[viewer.fitTarget.label, 'F']] : []),
    ...(viewer.customDoubleClick ? [] : [['Fit object', 'Double-click']]),
    ...(viewer.canStep ? [['Step through objects', '[  ]']] : []),
    ...[...viewer.controls.shortcuts].map(([key, panel]) => [panel.label, key]),
    ...orientationRows(viewer.orientations).flatMap(({ preset, alias }) =>
      preset.shortcut ? [[alias ? preset.label + ' (' + alias.label + ')' : preset.label, preset.shortcut]] : []
    )
  ]);
</script>

{#snippet option(label: string, key: 'grid' | 'scale' | 'labels' | 'coordinates')}
  <label class="flex min-h-ui-sm items-center justify-between gap-3">
    {label}<Switch aria-label={label} value={options[key]} onChange={(value) => (options[key] = value)} />
  </label>
{/snippet}

{#snippet speed(label: string, key: 'zoomSpeed' | 'orbitSpeed')}
  <div>
    <div class="flex items-center justify-between">
      <span>{label}</span>
      <span class="text-fg-muted tabular-nums">{options[key].toFixed(1)}×</span>
    </div>
    <Slider
      aria-label={label}
      value={options[key]}
      min={0.2}
      max={3}
      step={0.1}
      home={1}
      onChange={(value) => (options[key] = value)}
    />
  </div>
{/snippet}

{#snippet navigation()}
  <div class="grid gap-2 px-1">
    {@render speed('Zoom speed', 'zoomSpeed')}
    {#if canOrbit}{@render speed('Orbit speed', 'orbitSpeed')}{/if}
    <Button
      variant="secondary"
      disabled={options.zoomSpeed === 1 && options.orbitSpeed === 1}
      onclick={() => {
        options.zoomSpeed = 1;
        options.orbitSpeed = 1;
      }}
    >
      Reset speeds
    </Button>
  </div>
{/snippet}

<Panel label="Viewer settings" icon={Settings} shortcut="?" onshortcut={() => (tab = 'Navigation')}>
  <div class="grid gap-3">
    <RadioBar
      aria-label="Settings category"
      options={['Display', 'Navigation'] as const}
      value={tab}
      onChange={(value) => (tab = value)}
    />
    {#if tab === 'Display'}
      <div class="grid gap-1 px-1">
        <div class="flex items-center justify-between gap-2">
          Background
          <DropdownMenu.Root>
            <DropdownMenu.Trigger>
              {#snippet child({ props })}
                <Button
                  {...props}
                  variant="secondary"
                  size="sm"
                  class="w-24 justify-between *:grow *:justify-between"
                  aria-label={'Background, ' + backgroundLabels[options.background]}
                >
                  {backgroundLabels[options.background]}
                  <ChevronDown class="size-3" aria-hidden="true" />
                </Button>
              {/snippet}
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="end" portalProps={{ to: viewer.element }} class="pointer-events-auto">
              <DropdownMenu.RadioGroup value={options.background} aria-label="Background">
                {#each backgrounds as choice (choice)}
                  <DropdownMenu.RadioItem value={choice} onSelect={() => (options.background = choice)}>
                    {backgroundLabels[choice]}
                  </DropdownMenu.RadioItem>
                {/each}
              </DropdownMenu.RadioGroup>
            </DropdownMenu.Content>
          </DropdownMenu.Root>
        </div>
        {@render option(viewer.metricGrid ? '2D grid' : 'Grid', 'grid')}
        {#if mounted.has('scale')}{@render option('Scale bar', 'scale')}{/if}
        {#if mounted.has('labels')}{@render option('Hover information', 'labels')}{/if}
        {#if mounted.has('coordinates')}{@render option('Cursor coordinates', 'coordinates')}{/if}
        {#if mounted.has('gizmo') && (canOrbit || viewer.orientations.length > 1)}
          <div class="grid grid-cols-[auto_1fr] items-center gap-4">
            <span>Gizmo</span>
            <RadioBar
              aria-label="Gizmo style"
              size="xs"
              options={gizmoStyles}
              value={options.gizmo}
              display={(style) => style.charAt(0).toUpperCase() + style.slice(1)}
              onChange={(style) => (options.gizmo = style)}
            />
          </div>
        {/if}
        {#if viewer.canFullscreen}
          {@const Icon = viewer.fullscreen ? Minimize2 : Fullscreen}
          <Button variant="secondary" class="mt-2" onclick={viewer.toggleFullscreen}>
            <Icon class="size-3.5" aria-hidden="true" />
            {viewer.fullscreen ? 'Exit fullscreen' : 'Enter fullscreen'}
          </Button>
        {/if}
      </div>
    {:else}
      {@render navigation()}
      <div class="border-t border-line-muted px-1 pt-2 text-sm font-medium text-fg-muted">Shortcuts</div>
      <dl class="grid gap-2 px-1 text-sm">
        {#each shortcuts as [label, keys]}
          <div class="flex flex-wrap items-center justify-between gap-x-2">
            <dt class="text-fg-muted">{label}</dt>
            <dd>{keys}</dd>
          </div>
        {/each}
      </dl>
    {/if}
  </div>
</Panel>
