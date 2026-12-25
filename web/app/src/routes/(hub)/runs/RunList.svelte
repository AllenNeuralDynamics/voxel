<script lang="ts">
  import { createTable, functionalUpdate, renderSnippet } from '@tanstack/svelte-table';
  import type { HTMLAttributes } from 'svelte/elements';

  import { afterNavigate } from '$app/navigation';
  import { page } from '$app/state';
  import type { AcquisitionSummary } from '$lib/api/generated';
  import { isLive } from '$lib/models/acquisition';
  import { runTitle } from '$lib/ui/acquisition';
  import ColumnMenu from '$lib/ui/data-table/ColumnMenu.svelte';
  import DataTable from '$lib/ui/data-table/DataTable.svelte';
  import { proportionalSizing } from '$lib/ui/data-table/sizing';
  import FilterBar from '$lib/ui/filters/FilterBar.svelte';
  import HubAppBar from '$lib/ui/shell/app-bar/HubAppBar.svelte';
  import DirectoryFooter from '$lib/ui/shell/DirectoryFooter.svelte';
  import { useListNavigation } from '$lib/ui/shell/list-navigation.svelte';
  import StatusLabel from '$lib/ui/StatusLabel.svelte';
  import { moment, took, when } from '$lib/ui/time';
  import { Button } from '@voxel/kit';
  import { X } from '@voxel/kit/icons';
  import { layoutPrefs } from '@voxel/kit/pane';

  import { RUNS, runDestination, runPath, runSection, tableMin } from './navigation';
  import { canFilter, type Field } from './query';
  import { RunFilters, useRuns } from './runs.svelte';
  import { defaultVisibility, pinning, runColumns, tableOptions, volumeWidth, type Layout } from './table';
  import View from './View.svelte';

  const runs = useRuns();
  const { rem, selected: picked } = $derived(runs);
  const { label, preferenceKey } = RUNS;
  const preferences = layoutPrefs.pref<Layout>('columns:' + preferenceKey, {});
  let pane: HTMLElement;
  let width = $state(0);
  function measure(rect: DOMRectReadOnly) {
    if (runs.visible && rect.width) width = rect.width;
  }
  const compact = $derived(width < tableMin * rem);
  const showCrumb = $derived(width >= 26 * rem);
  const { items, result, query } = $derived(runs);
  const failed = $derived(result.isError && !result.isFetching);
  const paginated = $derived(runs.hasPrevious || runs.hasNext);
  const { filters: values, search } = $derived(query);
  const filtered = $derived(!!search || Object.keys(values).length > 0);
  const sorting = $derived([{ id: query.sort, desc: query.desc }]);
  const countWidth = $derived(volumeWidth(items));
  const layout = $derived(preferences.get());
  const columns = $derived(
    runColumns(rem, countWidth, {
      run: (row) => renderSnippet(runCell, row),
      status: (row) => renderSnippet(statusCell, row.status),
      sample: (row) => renderSnippet(sampleCell, row),
      station: (row) => renderSnippet(textCell, runs.stations.get(row.station_id) ?? row.station_id),
      instrument: (row) => renderSnippet(textCell, runs.instrumentName(row)),
      operator: (row) => renderSnippet(textCell, row.operator),
      started: (row) => renderSnippet(startCell, row),
      duration: (row) => renderSnippet(durationCell, row),
      volumes: (row) => renderSnippet(volumeCell, row)
    })
  );
  const visibility = $derived(layout.columnVisibility ?? defaultVisibility);
  const sizing = $derived(proportionalSizing(columns, { width, rem, visibility, weights: layout.weights }));
  const table = createTable({
    ...tableOptions,
    get data() {
      return items;
    },
    get columns() {
      return columns;
    },
    getRowId: (row) => row.id,
    initialState: { columnPinning: pinning },
    get state() {
      return {
        sorting,
        columnVisibility: visibility,
        columnOrder: layout.columnOrder ?? [],
        columnSizing: sizing.columnSizing
      };
    },
    onSortingChange: (update) => {
      const [next] = functionalUpdate(update, sorting);
      if (next) runs.setSort(next.id, next.desc);
    },
    onColumnVisibilityChange: (update) =>
      preferences.set({ ...layout, columnVisibility: functionalUpdate(update, visibility) }),
    onColumnOrderChange: (update) =>
      preferences.set({ ...layout, columnOrder: functionalUpdate(update, layout.columnOrder ?? []) }),
    onColumnSizingChange: (update) => preferences.set({ ...layout, weights: sizing.resize(table, update) })
  });
  const results = $derived(table.getRowModel().rows);
  const filters = new RunFilters(runs, statusChoice);
  const sorted = $derived(table.atoms.sorting.get()[0]);
  const hiddenSort = $derived(
    sorted && (compact ? sorted.id !== 'started' || !sorted.desc : !table.getColumn(sorted.id)?.getIsVisible())
      ? table.getColumn(sorted.id)?.columnDef.header
      : undefined
  );

  let destination: ReturnType<typeof runSection> = 'data';
  afterNavigate(() => {
    if (picked) destination = runSection(runDestination(page.route.id, page.params.profileId));
  });
  const { focusTable, focusSearch, listKey, rowEvents } = useListNavigation({
    list: runs,
    table,
    element: () => pane,
    href: (key) => runPath(key, runs.queryString, destination),
    compact: () => compact
  });
  function rowProps(row: AcquisitionSummary): HTMLAttributes<HTMLTableRowElement> {
    return { ...rowEvents(row.id), 'aria-selected': row.id === picked };
  }
</script>

{#snippet statusChoice(value: string)}
  <StatusLabel {value} />
{/snippet}

{#snippet tools(live: boolean)}
  {#if live}
    <FilterBar
      source={filters}
      items="runs"
      {values}
      {search}
      {rem}
      hasResults={!!results.length}
      loading={result.isPending}
      change={runs.setFilters}
      {focusTable}
    />
  {:else}
    <span class="w-24"></span>
  {/if}
{/snippet}
{#snippet runCell(row: AcquisitionSummary)}
  {@const title = runTitle(row)}
  <span class="block truncate font-medium underline-offset-[0.22em] in-focus-visible:underline" {title}>{title}</span>
{/snippet}
{#snippet statusCell(status: AcquisitionSummary['status'])}
  <div class="overflow-hidden"><StatusLabel value={status} /></div>
{/snippet}
{#snippet textCell(text: string)}
  <span class="block truncate" class:text-fg-faint={!text} title={text}>{text || '–'}</span>
{/snippet}

{#snippet sampleCell(row: AcquisitionSummary)}
  {@render textCell(row.samples.map((sample) => sample.name || sample.id).join(', '))}
{/snippet}
{#snippet startCell(row: AcquisitionSummary)}
  <span class="block truncate" title={moment(row.started_at)}
    >{#key runs.day}{row.started_at ? when(row.started_at) : '–'}{/key}</span
  >
{/snippet}
{#snippet durationCell(row: AcquisitionSummary)}
  <span class="block truncate"
    >{took(row.started_at, row.ended_at ?? (isLive(row) ? runs.asOf.toISOString() : null))}</span
  >
{/snippet}
{#snippet volumeCell(row: AcquisitionSummary)}
  {@const done = runs.completed(row).toLocaleString()}
  {@const visits = row.visits.toLocaleString()}
  <span class="block truncate" title={done + ' / ' + visits}>
    {done}<span class="text-fg-muted">{' / ' + visits}</span>
  </span>
{/snippet}

{#snippet empty()}
  <div class="flex flex-col items-center gap-2 py-10 text-sm text-fg-muted">
    {#if result.isPending}Loading runs…
    {:else if !result.isLoadingError && runs.hasPrevious}No runs on this page
    {:else if !result.isLoadingError && filtered}
      No matching runs
      <Button
        variant="secondary"
        onclick={() => {
          focusSearch();
          runs.clearFilters();
        }}>Clear search and filters</Button
      >
    {:else if !result.isLoadingError}No runs{/if}
  </div>
{/snippet}

<section
  class="@container/list relative flex h-full min-w-0 flex-col"
  bind:this={pane}
  bind:contentRect={null, measure}
  aria-label={label}
  tabindex="-1"
>
  {#if !picked}<h1 class="sr-only">{label}</h1>{/if}
  <HubAppBar class="@max-[26rem]/list:px-2" content={{ crumbs: showCrumb ? [{ label }] : [], tools }}>
    {#snippet end()}
      <View {table} {compact} changed={preferences.changed} reset={() => preferences.reset()} />
    {/snippet}
  </HubAppBar>
  {#if compact}
    <div class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
      <ul aria-label={label}>
        {#each results as row (row.id)}
          <li class="border-b border-line-faint">
            <button
              type="button"
              {...rowEvents(row.id)}
              onkeydown={listKey}
              aria-current={row.id === picked ? 'true' : undefined}
              class="flex w-full cursor-pointer flex-col gap-0.5 px-inset py-2 text-left text-sm tabular-nums hover:bg-tint-hover focus-visible:bg-tint-hover focus-visible:outline-hidden aria-current:bg-element-selected @max-[26rem]/list:px-2"
            >
              <span class="flex w-full items-baseline justify-between gap-3">
                {@render runCell(row.original)}
                <span class="shrink-0">{@render volumeCell(row.original)}</span>
              </span>
              <span class="flex w-full items-baseline justify-between gap-2 text-fg-muted">
                <StatusLabel value={row.original.status} />
                {@render startCell(row.original)}
              </span>
            </button>
          </li>
        {/each}
      </ul>
      {#if !results.length}{@render empty()}{/if}
    </div>
  {:else}
    <DataTable {label} {table} {rem} {rowProps} {empty} onkeydown={listKey}>
      {#snippet columnMenu(column, tabindex, setWidth)}
        {@const field = column.id as Field}
        <ColumnMenu
          {table}
          {field}
          {tabindex}
          {setWidth}
          sortLabels={column.columnDef.meta?.sortLabels}
          source={filters}
          chosen={canFilter(field) ? (values[field] ?? []) : []}
          onChange={(next) => runs.setFilters({ [field]: next })}
        />
      {/snippet}
    </DataTable>
  {/if}
  <DirectoryFooter label="Run pages" list={runs}>
    <span class="truncate" class:shrink-0={result.isSuccess && !filters.sampleSearchFailed} role="status">
      {#if failed && result.isRefetchError}Could not refresh runs
      {:else if failed}Could not load runs
      {:else if result.isPending}Loading…
      {:else if filters.sampleSearchFailed}Sample suggestions may be incomplete
      {:else}
        {@const total = result.data?.total ?? 0}
        {total.toLocaleString()}
        {filtered ? (total === 1 ? 'match' : 'matches') : total === 1 ? 'run' : 'runs'}
      {/if}
    </span>
    {#if hiddenSort}
      {@const resetSort = hiddenSort + (sorted.desc ? ' descending' : ' ascending') + ', reset to newest first'}
      <Button
        size="sm"
        variant="quiet"
        class="ml-auto min-w-0 shrink px-1 text-sm"
        title={resetSort}
        aria-label={resetSort}
        onclick={() => {
          focusTable();
          table.setSorting([{ id: 'started', desc: true }]);
        }}
      >
        <span class={['truncate', paginated && '@max-[28rem]/list:sr-only']}>{hiddenSort}</span>
        {sorted.desc ? '↓' : '↑'}
        <X class="size-3.5" aria-hidden="true" />
      </Button>
    {/if}
    {#if runs.outside}<span class="ml-auto truncate" title="Outside this page">Outside this page</span>{/if}
    {#if failed}<Button variant="secondary" onclick={() => result.refetch()}>Retry</Button>{/if}
  </DirectoryFooter>
</section>

<style>
  section :global(tr[data-list-row]:focus-visible td:first-child) {
    text-decoration: underline;
    text-underline-offset: 0.22em;
  }
</style>
