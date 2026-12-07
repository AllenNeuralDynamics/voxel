<script lang="ts">
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { getInstrumentSelection, getVoxelStation } from '$lib/context.svelte';
  import type { AcquisitionStatus, AcquisitionSummary } from '$lib/core/records';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { Button, Select } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';

  import type { LayoutProps } from './$types';

  let { children }: LayoutProps = $props();

  const STATUSES: AcquisitionStatus[] = ['running', 'completed', 'failed', 'cancelled', 'interrupted'];
  const SPANS = { any: 'Any time', today: 'Today', week: 'Last 7 days', month: 'Last 30 days' } as const;
  const DAYS: Record<keyof typeof SPANS, number | null> = { any: null, today: 0, week: 6, month: 29 };

  const station = getVoxelStation();
  const selection = getInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const picked = $derived(page.params.acquisitionId);
  const instrumentId = $derived(selection.instrument?.config?.id);

  let status = $state<AcquisitionStatus | 'all'>('all');
  let span = $state<keyof typeof SPANS>('any');
  let items = $state<AcquisitionSummary[]>([]);
  let next = $state<string | null>(null);
  let loaded = $state(false);
  const empty = $derived(loaded && items.length === 0 && picked === undefined);

  const query = $derived.by(() => {
    if (instrumentId === undefined) return undefined;
    const days = DAYS[span];
    const from = days === null ? undefined : new Date(new Date().setHours(0, 0, 0, 0) - days * 86_400_000);
    return {
      instrument: instrumentId,
      status: status === 'all' ? undefined : status,
      created_from: from?.toISOString()
    };
  });
  // The newest acquisition's revision on the feed: each save of a run that goes reads the first page again.
  const live = $derived(
    `${station.topics.get<string>('acquisition.id')}:${station.topics.get<number>('acquisition.revision')}`
  );

  $effect(() => {
    void live;
    const asked = query;
    if (!asked) return;
    void station.listAcquisitions(asked).then((found) => {
      if (asked !== query) return;
      items = found.items;
      next = found.next_cursor;
      loaded = true;
    }, reportFailure);
  });

  async function more(): Promise<void> {
    if (!query || next === null) return;
    const found = await station.listAcquisitions({ ...query, cursor: next });
    items = [...items, ...found.items];
    next = found.next_cursor;
  }

  // Coming in opens the newest acquisition; the History crumb still opens the list.
  let entered = false;
  $effect(() => {
    if (entered || !loaded) return;
    entered = true;
    if (picked === undefined && items[0]) {
      void goto(selection.href(name, `history/${items[0].id}`), { replaceState: true });
    }
  });

  const dayOf = (iso: string): string => {
    const [at, today] = [new Date(iso), new Date()];
    const days = Math.round((today.setHours(0, 0, 0, 0) - new Date(at).setHours(0, 0, 0, 0)) / 86_400_000);
    if (days === 0) return 'Today';
    if (days === 1) return 'Yesterday';
    return at.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  };
  const groups = $derived(
    [...new Set(items.map((item) => dayOf(item.created_at)))].map((day) => ({
      day,
      items: items.filter((item) => dayOf(item.created_at) === day)
    }))
  );
</script>

<!-- With no acquisitions there is nothing to show at the right, so the list takes the whole width. -->
<div class="@container/history h-full min-h-0">
  <div
    class={[
      'grid h-full min-h-0 grid-cols-[minmax(0,1fr)]',
      !empty && '@[59rem]/history:grid-cols-[22rem_minmax(0,1fr)]'
    ]}
  >
    <nav
      aria-label="Acquisitions"
      class={[
        'page-body min-h-0 border-line-faint pt-3',
        !empty && '@[59rem]/history:border-r',
        picked !== undefined && 'hidden @[59rem]/history:block'
      ]}
    >
      <div class="mb-3 grid grid-cols-2 gap-2">
        <Select
          size="sm"
          aria-label="Status"
          value={status}
          options={['all', ...STATUSES]}
          formatLabel={(value) => (value === 'all' ? 'All statuses' : displayName(value))}
          onChange={(value) => (status = value)}
        />
        <Select
          size="sm"
          aria-label="Created"
          value={span}
          options={Object.keys(SPANS) as (keyof typeof SPANS)[]}
          formatLabel={(key) => SPANS[key]}
          onChange={(value) => (span = value)}
        />
      </div>
      {#each groups as group, index (group.day)}
        <h2 class={['mb-1 text-sm text-fg-muted', index > 0 && 'mt-4']}>{group.day}</h2>
        <ul class="flex flex-col gap-px">
          {#each group.items as item (item.id)}
            {@const here = item.id === picked}
            <li>
              <a
                href={selection.href(name, `history/${item.id}`)}
                aria-current={here ? 'page' : undefined}
                class={[
                  '-mx-2 grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 rounded-sm px-2 py-1.5 hover:bg-element-hover',
                  here && 'bg-element-selected hover:bg-element-selected'
                ]}
              >
                <time class="tabular-nums" datetime={item.created_at}
                  >{new Date(item.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time
                >
                <span class="flex items-center gap-1.5 text-sm text-fg-muted">
                  <span class={['size-2 rounded-full', STATUS_TONES[item.status]]} aria-hidden="true"></span>
                  {displayName(item.status)}
                </span>
                <span class="col-span-full truncate text-sm text-fg-muted">
                  {item.tasks?.join(', ') ?? ''}
                </span>
              </a>
            </li>
          {/each}
        </ul>
      {:else}
        {#if loaded}<p class="text-sm text-fg-muted">No acquisitions</p>{/if}
      {/each}
      {#if next !== null}
        <Button variant="secondary" size="sm" class="mt-3 w-full" onclick={() => reportFailure(more())}
          >Show more</Button
        >
      {/if}
    </nav>
    <!-- Still rendered when empty, since the page sets the app bar. -->
    <div class={['min-h-0 min-w-0', empty ? 'hidden' : picked === undefined && 'hidden @[59rem]/history:block']}>
      {@render children()}
    </div>
  </div>
</div>
