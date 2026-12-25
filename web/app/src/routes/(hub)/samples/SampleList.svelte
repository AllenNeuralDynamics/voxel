<script lang="ts">
  import FilterBar from '$lib/ui/filters/FilterBar.svelte';
  import { distinctLabels } from '$lib/ui/labels';
  import DirectoryFooter from '$lib/ui/shell/DirectoryFooter.svelte';
  import { useListNavigation } from '$lib/ui/shell/list-navigation.svelte';
  import { moment } from '$lib/ui/time';
  import { Button, DropdownMenu } from '@voxel/kit';
  import { ArrowUpDown } from '@voxel/kit/icons';

  import { SampleFilters, useSamples } from './directory.svelte';
  import { isSort, sortOptions } from './navigation';

  const directory = useSamples();
  const { result } = directory;
  const { items, query } = $derived(directory);
  const { filters: values, search } = $derived(query);
  const filtered = $derived(!!search || Object.keys(values).length > 0);
  const labels = $derived(distinctLabels(items.map((s) => [s.id, s.name])));
  const filters = new SampleFilters(directory);
  let pane: HTMLElement;
  const sort = $derived(sortOptions[query.sort]);
  const direction = $derived(query.desc ? 'desc' : 'asc');
  const sortLabel = $derived('Sort samples by ' + sort.label.toLowerCase() + ', ' + sort[direction]);
  const date = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
  const currentYear = new Date().getFullYear();
  const datedYear = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  const { focusSearch, focusTable, listKey, rowEvents } = useListNavigation({
    list: directory,
    items: () => items,
    element: () => pane,
    href: directory.href,
    activate: directory.focusNotebook
  });

  export function focusList() {
    focusTable();
  }
</script>

{#snippet empty()}
  <div class="flex min-h-full flex-col items-center justify-center gap-2 p-inset text-sm text-fg-muted">
    {#if result.isPending}Loading samples…
    {:else if result.isLoadingError}Could not load samples
    {:else if directory.hasPrevious}No samples on this page
    {:else if filtered}
      No matching samples
      {#if search}
        <Button class="max-w-full" onclick={() => (directory.dialog = { kind: 'new', name: search })}
          ><span class="truncate">Create “{search}”</span></Button
        >
      {/if}
      <Button
        variant={search ? 'quiet' : 'secondary'}
        onclick={() => {
          focusSearch();
          directory.clear();
        }}>Clear search and filters</Button
      >
    {:else}No samples{/if}
  </div>
{/snippet}

<section
  class="@container/list relative flex h-full min-w-0 flex-col"
  bind:this={pane}
  aria-label="Samples"
  tabindex="-1"
>
  <div
    class="flex shrink-0 items-center gap-2 border-b border-line-muted py-2 pr-inset pl-[calc(var(--inset)-0.25rem)] @max-[24rem]/list:pr-3 @max-[24rem]/list:pl-2"
  >
    <FilterBar
      source={filters}
      items="samples"
      {values}
      {search}
      rem={directory.rem}
      hasResults={!!items.length}
      loading={result.isPending}
      change={directory.filter}
      {focusTable}
    />
    <DropdownMenu.Root>
      <DropdownMenu.Trigger>
        {#snippet child({ props })}
          <Button
            {...props}
            variant="secondary"
            size="icon"
            aria-label={sortLabel}
            title={sortLabel}
            class="aria-expanded:bg-element-hover"
          >
            <ArrowUpDown aria-hidden="true" class="size-4" />
          </Button>
        {/snippet}
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end" sideOffset={6} class="min-w-44">
        <DropdownMenu.RadioGroup
          aria-label="Sort by"
          value={query.sort}
          onValueChange={(id) => {
            if (isSort(id) && id !== query.sort) directory.setSort(id, id !== 'name');
          }}
        >
          {#each Object.entries(sortOptions) as [id, option] (id)}
            <DropdownMenu.RadioItem value={id} closeOnSelect={false}>{option.label}</DropdownMenu.RadioItem>
          {/each}
        </DropdownMenu.RadioGroup>
        <DropdownMenu.Separator />
        <DropdownMenu.RadioGroup
          aria-label="Direction"
          value={direction}
          onValueChange={(value) => directory.setSort(query.sort, value === 'desc')}
        >
          <DropdownMenu.RadioItem value="asc">{sort.asc}</DropdownMenu.RadioItem>
          <DropdownMenu.RadioItem value="desc">{sort.desc}</DropdownMenu.RadioItem>
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  </div>
  <div class="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
    <ul aria-label="Samples">
      {#each items as sample (sample.id)}
        {@const procedure = sample.last_procedure}
        {@const label = labels.get(sample.id) ?? sample.name}
        <!-- Preserve the identifier at the end of long, similarly named samples. -->
        {@const suffix = label.length > 20 ? Array.from(label).slice(-10).join('') : ''}
        <li class="border-b border-line-faint">
          <button
            type="button"
            {...rowEvents(sample.id)}
            onkeydown={listKey}
            aria-current={directory.selected === sample.id ? 'true' : undefined}
            class="flex w-full cursor-pointer flex-col gap-0.5 px-inset py-2 text-left text-sm tabular-nums hover:bg-tint-hover focus-visible:bg-tint-hover focus-visible:outline-hidden aria-current:bg-element-selected @max-[24rem]/list:px-3"
          >
            <span class="flex w-full items-baseline justify-between gap-3">
              <span
                class="flex min-w-0 font-medium underline-offset-[0.22em] in-focus-visible:underline"
                title={sample.name + ' / ' + sample.id}
              >
                <span class="truncate whitespace-pre">{label.slice(0, label.length - suffix.length)}</span
                >{#if suffix}<span class="max-w-[55%] shrink-0 truncate whitespace-pre">{suffix}</span>{/if}
              </span>
              {#if sample.run_count}
                <span class="shrink-0 text-fg-muted"
                  >{sample.run_count.toLocaleString()} {sample.run_count === 1 ? 'run' : 'runs'}</span
                >
              {/if}
            </span>
            <span class="flex w-full items-baseline justify-between gap-3 text-xs text-fg-muted">
              <span class="truncate" title={sample.type_name}>{sample.type_name}</span>
              {#if procedure}
                {@const at = new Date(procedure.started_at / 1000)}
                {@const iso = at.toISOString()}
                <span class="flex min-w-0 items-baseline" title={procedure.type_name + ', ' + moment(iso)}>
                  <span class="truncate">{procedure.type_name}</span><time class="shrink-0" datetime={iso}
                    >, {(at.getFullYear() === currentYear ? date : datedYear).format(at)}</time
                  >
                </span>
              {/if}
            </span>
          </button>
        </li>
      {/each}
    </ul>
    {#if !items.length}{@render empty()}{/if}
  </div>
  <DirectoryFooter label="Sample pages" list={directory}>
    <span class="truncate" class:shrink-0={result.isSuccess} role="status">
      {#if result.isError}{result.data ? 'Could not refresh samples' : 'Samples unavailable'}
      {:else if result.isPending}Loading…
      {:else}
        {@const total = result.data.total}
        {total.toLocaleString()}
        {filtered ? (total === 1 ? 'match' : 'matches') : total === 1 ? 'sample' : 'samples'}
      {/if}
    </span>
    {#if directory.selected && !directory.summary && result.isSuccess}
      <span class="ml-auto truncate" title="The selected sample is outside this page">
        <span class="@min-[26rem]/list:hidden">Off page</span>
        <span class="@max-[26rem]/list:hidden">Outside this page</span>
      </span>
    {/if}
    {#if result.isError}<Button size="sm" variant="secondary" onclick={() => result.refetch()}>Retry</Button>{/if}
  </DirectoryFooter>
</section>
