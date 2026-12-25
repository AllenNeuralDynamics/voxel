<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import { queries } from '$lib/api/queries';
  import type { Station } from '$lib/models/station.svelte';
  import type { InstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import { Button, DropdownMenu } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { Power } from '@voxel/kit/icons';

  import StatusDot, { type DotState } from './StatusDot.svelte';

  // The instrument crumb, and the menu that it opens: the instruments of this station, those with no group first, then
  // each group by name. The open instrument has a power button that asks before it closes the instrument.
  let {
    station,
    selection,
    disabled = false
  }: { station: Station; selection: InstrumentSelection; disabled?: boolean } = $props();

  let open = $state(false);

  const inventory = createQuery(() => ({
    ...queries.instruments(station.id),
    enabled: open && station.feed.state === 'connected'
  }));
  const openName = $derived(station.session?.instrument.name ?? null);
  const changing = $derived(station.status === 'opening' || station.status === 'closing');
  const groups = $derived.by(() => {
    const byGroup = new Map<string | null, string[]>();
    const sorted = Object.entries(inventory.data ?? {}).sort(([left], [right]) => left.localeCompare(right));
    for (const [name, { group }] of sorted) byGroup.set(group, [...(byGroup.get(group) ?? []), name]);
    return [...byGroup].sort(([left], [right]) => (left ?? '').localeCompare(right ?? ''));
  });

  const active = $derived<DotState>(
    selection.running ? { tone: 'run', word: 'Acquisition running' } : { tone: 'ok', word: 'Open' }
  );
  const closed: DotState = { tone: 'closed', word: 'Not open' };
  const shown = $derived(selection.selected ? (selection.selected === openName ? active : closed) : null);
</script>

<DropdownMenu.Root
  bind:open
  onOpenChange={(next) => {
    if (!next) selection.cancel();
  }}
>
  <DropdownMenu.Trigger
    {disabled}
    class="group flex max-w-64 min-w-0 cursor-pointer items-center self-stretch focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-40"
    aria-label={`Instrument: ${[selection.selected ?? 'none', shown?.word].filter(Boolean).join(', ')}`}
  >
    <span
      class="flex h-ui-sm min-w-0 items-center gap-1.5 rounded-md px-2 transition-colors group-hover:bg-element-hover group-data-[state=open]:bg-element-hover"
    >
      <span class={cn('min-w-0 truncate font-medium', shown && shown.tone !== 'closed' ? 'text-fg' : 'text-fg-muted')}>
        {selection.selected ?? 'Select instrument…'}
      </span>
      {#if shown}<StatusDot {...shown} />{/if}
    </span>
  </DropdownMenu.Trigger>

  <DropdownMenu.Content side="bottom" align="start" sideOffset={6} class="w-72">
    {#each groups as [group, entries], index (group)}
      {#if group !== null}
        {#if index}<DropdownMenu.Separator />{/if}
        <DropdownMenu.Label class="text-sm font-normal text-fg-muted">{group}</DropdownMenu.Label>
      {/if}
      {#each entries as name (name)}
        {@const state = name === openName ? active : closed}
        {@const closable = name === openName && !changing && !selection.running}
        <div class="relative">
          <DropdownMenu.Item
            class={cn(name === selection.selected && 'bg-element-selected data-highlighted:bg-element-selected')}
            aria-label={[name, state.word].filter(Boolean).join(', ')}
            onclick={() => selection.select(name)}
          >
            <span class={cn('min-w-0 flex-1 truncate', closable && 'pr-7')}>{name}</span>
            {#if name === openName}<StatusDot {...active} />{/if}
          </DropdownMenu.Item>
          {#if closable}
            <DropdownMenu.Item
              class="absolute inset-y-0.5 right-6 grid w-6 place-items-center p-0"
              aria-label={`Close ${name}`}
              title={`Close ${name}`}
              closeOnSelect={false}
              onclick={() => selection.askToClose()}
            >
              <Power class="size-3.5" aria-hidden="true" />
            </DropdownMenu.Item>
          {/if}
        </div>
      {/each}
    {:else}
      <DropdownMenu.Item disabled>
        {inventory.isPending
          ? 'Loading instruments…'
          : inventory.isError
            ? 'Instrument list unavailable'
            : 'No instruments'}
      </DropdownMenu.Item>
    {/each}
    {#if openName && selection.asking}
      <DropdownMenu.Separator />
      <div class="grid gap-2 rounded-sm bg-tint p-2">
        <p class="text-sm">Close {openName}?</p>
        <div class="flex justify-end gap-1">
          <Button size="sm" variant="ghost" disabled={selection.closing} onclick={() => selection.cancel()}
            >Cancel</Button
          >
          <Button
            size="sm"
            variant="danger"
            disabled={selection.closing}
            onclick={async () => {
              await selection.close();
              open = false;
            }}>Close</Button
          >
        </div>
      </div>
    {/if}
  </DropdownMenu.Content>
</DropdownMenu.Root>
