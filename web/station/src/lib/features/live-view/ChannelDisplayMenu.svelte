<script lang="ts">
  import type { Snippet } from 'svelte';

  import { getChannelPrefs, getColormaps, getLiveView } from '$lib/context.svelte';
  import { Button, NumberBox, Popover, TextBox } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { isValidHex } from '@voxel/kit/colors';
  import { Check } from '@voxel/kit/icons';

  import { Colormaps } from './colormaps.svelte';
  import LevelsPlot from './LevelsPlot.svelte';
  import { LiveView } from './live-view.svelte';

  /**
   * The display menu of 1 channel on 1 camera, opened from its color dot or from `children`: the histogram's range, its
   * levels plot, where auto levels fall, and its colormap. `label` is for screen readers. On the left, the offset clears
   * the dot's channel card by 12px.
   */
  interface Props {
    profileId: string;
    channel: string;
    camera: string;
    label: string;
    side?: 'left' | 'top';
    triggerClass?: string;
    children?: Snippet;
  }

  let { profileId, channel, camera, label, side = 'left', triggerClass, children }: Props = $props();
  const liveView = getLiveView();
  const autoLevels = $derived(liveView.autoLevels(camera));
  const range = $derived(liveView.window(camera));
  const max = $derived(liveView.cameras.get(camera)?.maxValue ?? 65535);

  const prefs = getChannelPrefs();
  const colormaps = getColormaps();
  const choice = $derived(prefs.colormap(profileId, channel, camera));
  const color = $derived(prefs.color(profileId, channel, camera));
  const auto = $derived(prefs.autoColor(profileId, channel, camera));
  const choiceName = $derived(
    choice === Colormaps.AUTO ? 'auto' : isValidHex(choice) ? 'custom' : colormaps.name(choice)
  );

  let open = $state(false);
  let search = $state('');
  let searchInput = $state<HTMLInputElement | null>(null);
  let hexInput = $state<HTMLInputElement | null>(null);

  const found = $derived.by(() => {
    const query = search.trim().toLowerCase();
    if (!query) return null;
    // Includes colormaps in hidden groups or in no group.
    const ids = new Set([...colormaps.groups.flatMap((group) => group.ids), ...colormaps.all.map((each) => each.id)]);
    return [...ids].filter((id) => colormaps.name(id).toLowerCase().includes(query));
  });

  function pick(value: string): void {
    prefs.setColormap(profileId, channel, camera, value);
    open = false;
  }

  // Holds invalid text so the person can correct it.
  let hexText = $state('');
  let hexBad = $state(false);

  /** Accepts 3 or 6 hex digits, with or without `#`; invalid text stays in the box. */
  function applyHex(text: string): void {
    const typed = text.trim();
    const hex = typed.startsWith('#') ? typed : `#${typed}`;
    hexBad = typed !== '' && !isValidHex(hex);
    hexText = hexBad ? text : '';
    if (typed !== '' && !hexBad) pick(hex);
  }
</script>

{#snippet swatch(value: string, name: string, gradient: string)}
  <button
    type="button"
    class={cn(
      'flex min-w-0 cursor-pointer items-center gap-1.5 rounded-sm px-1.5 py-1 text-sm text-fg-muted outline-none hover:bg-element-hover hover:text-fg focus-visible:ring-2 focus-visible:ring-focus',
      choice === value && 'bg-element-selected text-fg ring-1 ring-control-line'
    )}
    aria-label="Select colormap {name}"
    aria-pressed={choice === value}
    onclick={() => pick(value)}
  >
    <span class="h-2.5 w-7 shrink-0 rounded-xs border border-line-faint" style:background={gradient}></span>
    <span class="truncate">{name}</span>
  </button>
{/snippet}

<Popover.Root
  bind:open
  onOpenChange={(now) => {
    if (now) return;
    hexText = '';
    hexBad = false;
  }}
>
  <Popover.Trigger
    class={triggerClass ?? '-m-1.5 shrink-0 cursor-pointer rounded-sm p-1.5 hover:bg-tint aria-expanded:bg-tint'}
    title="Colormap: {choiceName}"
    aria-label="Display of {label} (colormap: {choiceName})"
  >
    {#if children}
      {@render children()}
    {:else}
      <span class="block size-2.5 rounded-full" style:background-color={color}></span>
    {/if}
  </Popover.Trigger>
  <Popover.Content
    class="flex w-auto flex-col p-0"
    {side}
    align="start"
    sideOffset={side === 'left' ? 22 : 6}
    onOpenAutoFocus={(event) => {
      event.preventDefault();
      searchInput?.focus();
    }}
  >
    <div class="grid gap-1.5 border-b border-line-faint p-2 text-sm">
      <div class="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-1.5">
        <NumberBox
          value={range[0]}
          min={0}
          max={range[1] - 1}
          step={1}
          onChange={(value) => liveView.setWindow(camera, [value, range[1]])}
          aria-label="Range low"
        />
        <button
          type="button"
          class={['toggle', liveView.autoRanged(camera) && 'on']}
          title="Fit the range to the data"
          aria-pressed={liveView.autoRanged(camera)}
          onclick={() => liveView.setWindow(camera, undefined)}>Fit</button
        >
        <NumberBox
          value={range[1]}
          min={range[0] + 1}
          {max}
          step={1}
          onChange={(value) => liveView.setWindow(camera, [range[0], value])}
          aria-label="Range high"
        />
      </div>
      <div class="rounded-sm bg-image px-1.5 pt-1.5 pb-1" style:--plot-h="60px">
        <LevelsPlot {camera} />
      </div>
      <div class="grid grid-cols-[auto_minmax(0,1fr)_minmax(0,1fr)] items-center gap-1.5">
        <button
          type="button"
          class={['toggle filled', liveView.autoLeveled(camera) && 'on']}
          title="Auto levels"
          aria-pressed={liveView.autoLeveled(camera)}
          onclick={() => liveView.setLevels(camera, undefined)}>Auto</button
        >
        <NumberBox
          value={autoLevels.black}
          min={0}
          max={autoLevels.white - 0.001}
          step={0.001}
          decimals={3}
          home={LiveView.AUTO_BLACK_PERCENT}
          suffix="%"
          onChange={(value) => liveView.setAutoLevels(camera, { ...autoLevels, black: value })}
          aria-label="Auto black percentile"
        />
        <NumberBox
          value={autoLevels.white}
          min={autoLevels.black + 0.001}
          max={100}
          step={0.001}
          decimals={3}
          home={LiveView.AUTO_WHITE_PERCENT}
          suffix="%"
          onChange={(value) => liveView.setAutoLevels(camera, { ...autoLevels, white: value })}
          aria-label="Auto white percentile"
        />
        <span class="px-1.5 text-fg-muted">Limit</span>
        <NumberBox
          value={autoLevels.floor}
          min={0}
          max={autoLevels.ceiling - 1}
          step={1}
          home={0}
          prefix="≥"
          onChange={(value) => liveView.setAutoLevels(camera, { ...autoLevels, floor: value })}
          aria-label="Auto black floor"
        />
        <NumberBox
          value={autoLevels.ceiling}
          min={autoLevels.floor + 1}
          {max}
          step={1}
          home={max}
          prefix="≤"
          onChange={(value) => liveView.setAutoLevels(camera, { ...autoLevels, ceiling: value })}
          aria-label="Auto white ceiling"
        />
      </div>
    </div>
    <div class="max-h-60 overflow-y-auto px-2 py-2">
      <div class="swatches">
        {@render swatch(Colormaps.AUTO, 'auto', colormaps.gradient(auto))}
      </div>
      {#if found}
        {#if found.length > 0}
          <div class="swatches pt-2">
            {#each found as id (id)}
              {@render swatch(id, colormaps.name(id), colormaps.gradient(id))}
            {/each}
          </div>
        {:else}
          <div class="px-1.5 pt-2 text-sm text-fg-muted">No matches</div>
        {/if}
      {:else}
        {#each colormaps.shownGroups as group (group.id)}
          <div class="px-1.5 pt-2.5 pb-1 text-sm text-fg-muted">{group.label}</div>
          <div class="swatches">
            {#each group.ids as id (id)}
              {@render swatch(id, colormaps.name(id), colormaps.gradient(id))}
            {/each}
          </div>
        {/each}
      {/if}
    </div>

    <!-- Enter must not also press the button that gets focus when the menu closes. -->
    <div
      class="grid grid-cols-[minmax(0,1fr)_7.5rem] gap-1.5 border-t border-line-faint p-2"
      style:--hex-color={color}
      role="presentation"
      onkeydown={(event) => {
        if (event.key === 'Enter') event.preventDefault();
      }}
    >
      <TextBox
        live
        bind:ref={searchInput}
        value={search}
        onChange={(text) => (search = text)}
        placeholder="Search colormaps…"
        aria-label="Search colormaps"
        class="min-w-0"
      />
      <TextBox
        bind:ref={hexInput}
        value={hexText}
        onChange={applyHex}
        placeholder={color}
        aria-label="Custom hex color"
        aria-invalid={hexBad}
        class={cn('min-w-0 border-l-[3px] border-l-(--hex-color) font-mono', hexBad && 'ring-danger-fg!')}
      >
        <!-- The box keeps focus until the click; blur then submits the text. -->
        <Button
          variant="ghost"
          size="icon-sm"
          class="h-full rounded-none text-fg-muted"
          aria-label="Apply custom hex color"
          onmousedown={(event) => event.preventDefault()}
          onclick={() => hexInput?.blur()}
        >
          <Check class="size-3.5" aria-hidden="true" />
        </Button>
      </TextBox>
    </div>
  </Popover.Content>
</Popover.Root>

<style>
  .toggle {
    cursor: pointer;
    border-radius: var(--radius-sm);
    padding: 0.125rem 0.375rem;
    text-align: left;
    color: var(--color-fg-muted);
  }
  .toggle.filled {
    background: var(--color-element-bg);
  }
  .toggle:hover {
    background: var(--color-element-hover);
    color: var(--color-fg);
  }
  .toggle.on {
    color: var(--color-fg);
  }
  .toggle.filled.on {
    background: var(--color-element-selected);
  }
  .toggle:focus-visible {
    outline: 2px solid var(--color-focus);
  }
  .swatches {
    display: grid;
    /* The menu is as wide as its 2 columns. A column holds the colors and the longest name. */
    grid-template-columns: repeat(2, 8rem);
    gap: 0.125rem 0.25rem;
  }
</style>
