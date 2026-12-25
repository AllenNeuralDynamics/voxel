<script lang="ts" generics="T extends RowData, K extends string">
  import type { RowData, SortDirection } from '@tanstack/svelte-table';
  import { tick } from 'svelte';

  import FilterEditor from '$lib/ui/filters/FilterEditor.svelte';
  import type { FilterSource } from '$lib/ui/filters/filters';
  import { Button, Label, NumberBox, Popover, RadioBar } from '@voxel/kit';
  import { ArrowLeft, ArrowLeftRight, ArrowRight, EyeOff, ListFilter } from '@voxel/kit/icons';

  import type { Grid, SetColumnWidth } from './table';

  let {
    table,
    source,
    field,
    chosen,
    onChange,
    setWidth,
    sortLabels = { asc: 'A–Z', desc: 'Z–A' },
    tabindex = 0
  }: {
    table: Grid<T>;
    source: FilterSource<K>;
    field: K;
    chosen: string[];
    onChange: (next: string[]) => void;
    setWidth: SetColumnWidth;
    sortLabels?: Record<SortDirection, string>;
    tabindex?: number;
  } = $props();

  let open = $state(false);
  const column = $derived(table.getColumn(field)!);
  const numeric = $derived(column.columnDef.meta?.numeric);
  const sorted = $derived(column.getIsSorted());
  const directions: SortDirection[] = $derived(column.getFirstSortDir() === 'desc' ? ['desc', 'asc'] : ['asc', 'desc']);
  const label = $derived(source.label(field));
  const summary = $derived(chosen.length ? source.summary(field, chosen) : '');
  const actions = $derived(label + ' column menu');
  let trigger = $state<HTMLButtonElement | null>(null);
  const name = $derived(actions + (summary ? ', filtered by ' + summary : ''));
  const widthId = $props.id();
  const pixels = $derived(Math.round(column.getSize()));
  let editing = $state(false);
  let width = $state(0);
  let input = $state<HTMLInputElement | null>(null);
  let opener: HTMLButtonElement;

  function editWidth(event: MouseEvent & { currentTarget: HTMLButtonElement }) {
    opener = event.currentTarget;
    width = pixels;
    editing = true;
    void tick().then(() => input?.focus());
  }

  function applyWidth(value?: number) {
    setWidth(value);
    open = false;
  }

  function hide() {
    const header = trigger?.closest('th');
    const neighbor = header?.nextElementSibling ?? header?.previousElementSibling;
    open = false;
    column.toggleVisibility(false);
    void tick().then(() => neighbor?.querySelector('button')?.focus());
  }

  function sort(direction: SortDirection) {
    if (direction !== sorted) column.toggleSorting(direction === 'desc');
    open = false;
  }
</script>

<Popover.Root
  {open}
  onOpenChange={(next) => {
    if (next) editing = false;
    open = next;
  }}
>
  <Popover.Trigger
    bind:ref={trigger}
    {tabindex}
    aria-label={name}
    title={name}
    class={[
      'absolute inset-0 flex h-full w-full cursor-pointer items-center gap-1 px-[inherit] hover:bg-tint-hover hover:text-fg focus-visible:-outline-offset-2 aria-expanded:bg-element-hover aria-expanded:text-fg',
      numeric && 'justify-end',
      sorted && 'text-fg'
    ]}
  >
    <span class="truncate">{label}</span>
    {#if chosen.length}
      <ListFilter class={['size-3 shrink-0 text-fg-muted', numeric && 'order-first']} aria-hidden="true" />
    {/if}
    {#if sorted}
      <ArrowRight
        class={['size-3 shrink-0', !numeric && 'ml-auto', sorted === 'desc' ? 'rotate-90' : '-rotate-90']}
        aria-hidden="true"
      />
    {/if}
  </Popover.Trigger>
  <Popover.Content
    role="dialog"
    align={numeric ? 'end' : 'start'}
    sideOffset={4}
    collisionPadding={8}
    aria-label={editing ? 'Resize ' + label : actions}
    onkeydown={(event) => {
      if (event.target !== input || event.key !== 'Enter' || event.isComposing) return;
      // NumberBox commits on blur and can lose focus before the form submits.
      event.preventDefault();
      input?.blur();
      applyWidth(width);
    }}
    class="flex max-h-(--bits-popover-content-available-height) w-64 max-w-[calc(100vw-1rem)] flex-col gap-0 overflow-y-auto p-0 has-data-custom-range:w-80"
  >
    {#if editing}
      <form
        onsubmit={(event) => {
          event.preventDefault();
          applyWidth(width);
        }}
      >
        <div class="flex items-center gap-1 px-1.5 pt-1.5 font-medium">
          <Button
            type="button"
            size="icon-sm"
            variant="quiet"
            aria-label="Back to column menu"
            onclick={() => {
              editing = false;
              void tick().then(() => opener.focus());
            }}
          >
            <ArrowLeft class="size-3.5" aria-hidden="true" />
          </Button>
          Resize {label}
        </div>
        <div class="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-3 p-3">
          <Label for={widthId}>Width</Label>
          <NumberBox
            id={widthId}
            bind:ref={input}
            value={width}
            onChange={(next) => (width = next)}
            min={column.columnDef.minSize}
            max={column.columnDef.maxSize}
            step={1}
            decimals={0}
            suffix="px"
          />
        </div>
        <div class="flex items-center justify-between border-t border-line-muted p-2">
          <Button type="button" variant="quiet" title="Restore automatic width" onclick={() => applyWidth()}
            >Auto</Button
          >
          <Button type="submit" variant="secondary">Apply</Button>
        </div>
      </form>
    {/if}
    <div class={editing ? 'hidden' : 'flex min-h-0 flex-col'}>
      <FilterEditor {source} {field} heading="Filter" {chosen} {onChange} close={() => (open = false)}>
        {#snippet before()}
          {#if column.getCanSort()}
            <div
              class="flex shrink-0 items-center justify-between gap-3 border-line-muted px-3 py-2"
              class:border-b={!!source.editor(field)}
            >
              <span class="text-sm font-medium">Sort</span>
              <RadioBar
                aria-label="Sort {label}"
                class="w-40"
                value={sorted || null}
                options={directions}
                display={(direction) => sortLabels[direction]}
                onChange={sort}
              />
            </div>
          {/if}
        {/snippet}
        {#snippet after()}
          {#if column.getCanResize() || column.getCanHide()}
            <div class="flex shrink-0 flex-col border-t border-line-muted p-1">
              {#if column.getCanResize()}
                <Button
                  type="button"
                  variant="ghost"
                  size="md"
                  class="justify-start gap-2 text-base font-normal"
                  onclick={editWidth}
                >
                  <ArrowLeftRight class="size-3.5 text-fg-muted" aria-hidden="true" />
                  Resize column…
                </Button>
              {/if}
              {#if column.getCanHide()}
                <Button
                  type="button"
                  variant="ghost"
                  size="md"
                  class="justify-start gap-2 text-base font-normal"
                  onclick={hide}
                >
                  <EyeOff class="size-3.5 text-fg-muted" aria-hidden="true" />
                  Hide column
                </Button>
              {/if}
            </div>
          {/if}
        {/snippet}
      </FilterEditor>
    </div>
  </Popover.Content>
</Popover.Root>
