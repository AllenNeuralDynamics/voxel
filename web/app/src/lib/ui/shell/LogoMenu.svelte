<script lang="ts" module>
  export type MenuAction = { href?: string; onclick?: (event: MouseEvent) => void };
</script>

<script lang="ts">
  import { shortcutText } from '$lib/ui/shortcuts';
  import { SHORTCUTS } from '$lib/ui/shortcuts/registry';
  import { DropdownMenu, VoxelLogo } from '@voxel/kit';
  import { Contrast, Palette, Settings } from '@voxel/kit/icons';
  import { ModeSwitch, type ThemeId, themes } from '@voxel/kit/style';

  import type { StageBarSettings } from './layout';

  // The station's own items show only in the windows of a station.
  let {
    station
  }: {
    station?: {
      show?: { label: string; icon: typeof Settings } & MenuAction;
      settings: MenuAction;
      docked: boolean;
      onDock: (docked: boolean) => void;
      stageBar: StageBarSettings;
      diagnostics: { open: boolean; toggle: () => void };
    };
  } = $props();

  let trigger = $state<HTMLElement | null>(null);
  // The menu hangs from the top bar, level with the station and instrument menus: 1px less gap, for the bar's border.
  // It keeps the same gap from the window's left edge.
  const bar = $derived(trigger?.closest<HTMLElement>('.app-bar') ?? trigger);

  const prefs = $derived(themes.prefs.get());

  /** As in Settings: picks the theme of `variant`, and shows that variant, so the pick shows at once. */
  function pick(variant: 'light' | 'dark', id: ThemeId): void {
    if (variant === 'light') themes.setLight(id);
    else themes.setDark(id);
    if (themes.resolvedMode !== variant) themes.setMode(variant);
  }
</script>

{#snippet item(label: string, action: MenuAction, icon?: typeof Settings)}
  {#if action.href}
    <DropdownMenu.Item>
      {#snippet child({ props })}
        <a {...props} href={action.href} onclick={action.onclick}>
          {#if icon}{@const Icon = icon}<Icon class="size-4" aria-hidden="true" />{/if}
          {label}
        </a>
      {/snippet}
    </DropdownMenu.Item>
  {:else}
    <DropdownMenu.Item onclick={action.onclick}>
      {#if icon}{@const Icon = icon}<Icon class="size-4" aria-hidden="true" />{/if}
      {label}
    </DropdownMenu.Item>
  {/if}
{/snippet}

{#snippet group(label: string)}
  <DropdownMenu.GroupHeading class="py-1 text-xs font-normal text-fg-muted">{label}</DropdownMenu.GroupHeading>
{/snippet}

{#snippet viewItem(
  label: string,
  shortcut: 'stageBar' | 'diagnostics',
  checked: boolean,
  toggle: () => void,
  disabled = false
)}
  <DropdownMenu.CheckboxItem
    {checked}
    {disabled}
    onCheckedChange={toggle}
    closeOnSelect={false}
    textValue={label}
    aria-keyshortcuts={SHORTCUTS[shortcut].keys}
  >
    {label}
    <DropdownMenu.Shortcut aria-hidden="true">{shortcutText(shortcut)}</DropdownMenu.Shortcut>
  </DropdownMenu.CheckboxItem>
{/snippet}

{#snippet themeList(variant: 'light' | 'dark')}
  <DropdownMenu.RadioGroup value={prefs[variant]} onValueChange={(id) => pick(variant, id as ThemeId)}>
    {@render group(variant === 'light' ? 'Light theme' : 'Dark theme')}
    {#each themes.list.filter((theme) => theme.swatches[variant]) as theme (theme.id)}
      <!-- The menu stays open, so themes can be tried one after another. -->
      <DropdownMenu.RadioItem value={theme.id} closeOnSelect={false}>
        {theme.name}
        <span class="ml-auto flex gap-0.5 pl-4" aria-hidden="true">
          {#each theme.swatches[variant] ?? [] as color, index (index)}
            <span class="size-3 rounded-full border border-line-faint" style:background={color}></span>
          {/each}
        </span>
      </DropdownMenu.RadioItem>
    {/each}
  </DropdownMenu.RadioGroup>
{/snippet}

<DropdownMenu.Root>
  <DropdownMenu.Trigger
    bind:ref={trigger}
    class="grid h-ui-md w-full place-items-center rounded-xl hover:bg-tint data-[state=open]:bg-tint"
    aria-label="Voxel menu"
  >
    <VoxelLogo class="size-6" />
  </DropdownMenu.Trigger>
  <DropdownMenu.Content customAnchor={bar} side="bottom" align="start" sideOffset={5} alignOffset={5} class="min-w-56">
    {#if station}
      {#if station.show}
        {@render item(station.show.label, station.show, station.show.icon)}
        <DropdownMenu.Separator />
      {/if}
      {@const stage = station.stageBar}
      <DropdownMenu.Group>
        {@render group('View')}
        <DropdownMenu.CheckboxItem bind:checked={() => station!.docked, station.onDock} closeOnSelect={false}>
          Dock Live
        </DropdownMenu.CheckboxItem>
        {@render viewItem('Stage bar', 'stageBar', stage.shown, stage.toggle, !stage.available)}
        <DropdownMenu.CheckboxItem
          bind:checked={stage.ranges.get, stage.ranges.set}
          disabled={!stage.shown}
          closeOnSelect={false}
        >
          Show axis ranges
        </DropdownMenu.CheckboxItem>
        {@render viewItem(
          stage.pane === 'live' ? 'Stream and power' : 'Diagnostics',
          'diagnostics',
          station.diagnostics.open,
          station.diagnostics.toggle
        )}
      </DropdownMenu.Group>
      <DropdownMenu.Separator />
    {/if}
    <DropdownMenu.Group>
      {#if station}{@render group('Appearance')}{/if}
      <div class="flex min-h-[calc(1lh+var(--spacing)*3)] items-center gap-2 px-2 text-base">
        <Contrast class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />
        <span class="flex-1 pr-3">Mode</span>
        <ModeSwitch size="xs" class="w-36 shrink-0" />
      </div>
      <DropdownMenu.Sub>
        <DropdownMenu.SubTrigger><Palette aria-hidden="true" />Theme</DropdownMenu.SubTrigger>
        <DropdownMenu.SubContent class="w-60">
          {@render themeList('light')}
          <DropdownMenu.Separator />
          {@render themeList('dark')}
        </DropdownMenu.SubContent>
      </DropdownMenu.Sub>
    </DropdownMenu.Group>
    {#if station}
      <DropdownMenu.Separator />
      {@render item('Settings', station.settings, Settings)}
    {/if}
  </DropdownMenu.Content>
</DropdownMenu.Root>
