<script lang="ts">
  import type { Station } from '$lib/models/station.svelte';
  import { useHub } from '$lib/ui/shell/context';
  import { HUB_WINDOW, STATION_WINDOW, windowLink } from '$lib/ui/shell/windows.svelte';
  import { DropdownMenu } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { ExternalLink } from '@voxel/kit/icons';

  import StatusDot, { stationDot } from './StatusDot.svelte';

  // The station crumb, and the menu that it opens: the hub first, then each station of the hub with what it has open.
  // Station choices navigate locally in the Station tab. Hub and detached Live send them to that tab.
  let {
    station = null,
    link = station ? undefined : (path) => windowLink(STATION_WINDOW, path),
    disabled = false
  }: {
    station?: Station | null;
    link?: (path: string) => ReturnType<typeof windowLink>;
    disabled?: boolean;
  } = $props();

  const hub = useHub();
  let open = $state(false);

  // A link to the other tab stops its click, which also stops the menu's own close.
  function closing(link: ReturnType<typeof windowLink>): ReturnType<typeof windowLink> {
    return {
      ...link,
      onclick: (event) => {
        link.onclick(event);
        open = false;
      }
    };
  }
</script>

<DropdownMenu.Root bind:open>
  <DropdownMenu.Trigger
    {disabled}
    class="group flex max-w-64 min-w-0 cursor-pointer items-center self-stretch focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-40"
    aria-label={station ? `Station: ${station.name}` : 'Hub: stations'}
  >
    <span
      class="flex h-ui-sm min-w-0 items-center rounded-md px-2 transition-colors group-hover:bg-element-hover group-data-[state=open]:bg-element-hover"
    >
      <span class={cn('min-w-0 truncate', station ? 'text-fg-muted' : 'font-medium text-fg')}>
        {station ? station.name : 'Hub'}
      </span>
    </span>
  </DropdownMenu.Trigger>

  <DropdownMenu.Content side="bottom" align="start" sideOffset={6} class="w-72">
    {#if station}
      <DropdownMenu.Item>
        {#snippet child({ props })}
          <a {...props} {...closing(windowLink(HUB_WINDOW, '/'))} aria-label="Hub, opens in the hub tab">
            <span class="min-w-0 flex-1 truncate font-medium">Hub</span>
            <ExternalLink aria-hidden="true" />
          </a>
        {/snippet}
      </DropdownMenu.Item>
      <DropdownMenu.Separator />
    {/if}
    {#each hub.stations as listed (listed.id)}
      {@const current = listed.id === station?.id}
      {@const path = `/stations/${listed.id}`}
      {@const dot = stationDot(listed.online, listed.status, listed.activities)}
      {@const line = listed.online ? (listed.session?.instrument_name ?? 'No open instrument') : 'Offline'}
      <DropdownMenu.Item
        class={cn(
          current && 'bg-element-selected data-highlighted:bg-element-selected',
          !listed.online && 'text-fg-muted'
        )}
      >
        {#snippet child({ props })}
          <a
            {...props}
            {...link ? closing(link(path)) : { href: path }}
            aria-current={current ? 'page' : undefined}
            aria-label={[listed.name, line, dot.word]
              .filter((word, index, all) => all.indexOf(word) === index)
              .join(', ')}
          >
            <span class="flex min-w-0 flex-1 flex-col">
              <span class="truncate">{listed.name}</span>
              <span class="truncate text-sm text-fg-muted">{line}</span>
            </span>
            <StatusDot {...dot} />
          </a>
        {/snippet}
      </DropdownMenu.Item>
    {:else}
      <DropdownMenu.Item disabled>No stations</DropdownMenu.Item>
    {/each}
  </DropdownMenu.Content>
</DropdownMenu.Root>
