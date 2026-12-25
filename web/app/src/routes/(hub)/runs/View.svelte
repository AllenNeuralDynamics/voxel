<script lang="ts">
  import { tick } from 'svelte';

  import type { AcquisitionSummary } from '$lib/api/generated';
  import type { Grid } from '$lib/ui/data-table/table';
  import { Button, Checkbox, Popover, Select } from '@voxel/kit';
  import { ArrowRight, GripVertical, Settings } from '@voxel/kit/icons';
  import * as Sortable from '@voxel/kit/sortable';

  let {
    table,
    compact,
    changed,
    reset
  }: {
    table: Grid<AcquisitionSummary>;
    compact: boolean;
    changed: boolean;
    reset: () => void;
  } = $props();

  const prefix = $props.id();
  const sorted = $derived(table.atoms.sorting.get()[0]);
  const columns = $derived(
    table
      .getAllColumns()
      .filter((c) => c.getCanSort())
      .map((c) => c.id)
  );
  const fixed = $derived(table.getStartLeafColumns().map((c) => c.id));
  const movable = $derived(table.getCenterLeafColumns().map((c) => c.id));
  const label = (id: string) => String(table.getColumn(id)?.columnDef.header ?? id);
  let announcement = $state('');

  function sort(id: string, desc?: boolean) {
    table.getColumn(id)?.toggleSorting(desc);
  }

  function reorder(ids: string[]) {
    table.setColumnOrder([...fixed, ...ids]);
  }

  function move(event: KeyboardEvent, index: number) {
    if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const next = index + (['ArrowUp', 'ArrowLeft'].includes(event.key) ? -1 : 1);
    if (!movable[next]) return;
    const handle = event.currentTarget as HTMLButtonElement;
    const order = [...movable];
    const [id] = order.splice(index, 1);
    order.splice(next, 0, id);
    reorder(order);
    announcement = label(id) + ' moved to column ' + (fixed.length + next + 1);
    void tick().then(() => handle.focus());
  }
</script>

{#snippet visibility(id: string)}
  {@const column = table.getColumn(id)!}
  <label class="flex h-ui-md flex-1 items-center gap-2" for={prefix + id}>
    <Checkbox
      id={prefix + id}
      aria-label={label(id)}
      value={column.getIsVisible()}
      disabled={!column.getCanHide()}
      onChange={(visible) => column.toggleVisibility(visible)}
    />
    {label(id)}
  </label>
{/snippet}

<Popover.Root>
  <Popover.Trigger>
    {#snippet child({ props })}
      <Button
        {...props}
        variant="secondary"
        size="md"
        aria-label="View"
        title="View"
        class="text-base aria-expanded:bg-element-hover @max-[42rem]/list:size-ui-md @max-[42rem]/list:p-0"
      >
        <Settings aria-hidden="true" class="size-4" /><span class="@max-[42rem]/list:sr-only">View</span>
      </Button>
    {/snippet}
  </Popover.Trigger>
  <Popover.Content
    align="end"
    sideOffset={6}
    class="flex max-h-[min(38rem,var(--bits-popover-content-available-height))] w-72 max-w-[calc(100vw-1.5rem)] flex-col gap-0 overflow-y-auto p-0"
  >
    <div class="flex shrink-0 items-center justify-between gap-3 p-3" class:border-b={!compact}>
      <span class="shrink-0 text-fg-muted">Sort by</span>
      <div class="flex items-center gap-1">
        <Select
          class="w-32"
          aria-label="Sort by"
          options={columns}
          value={sorted.id}
          formatLabel={label}
          onChange={(id) => sort(id)}
        />
        <Button
          size="icon-sm"
          variant="secondary"
          title={sorted.desc ? 'Descending' : 'Ascending'}
          aria-label={sorted.desc ? 'Sort ascending' : 'Sort descending'}
          onclick={() => sort(sorted.id, !sorted.desc)}
        >
          <ArrowRight class={['size-3.5', sorted.desc ? 'rotate-90' : '-rotate-90']} aria-hidden="true" />
        </Button>
      </div>
    </div>
    {#if !compact}
      <div class="flex shrink-0 items-center justify-between pt-1.5 pr-1.5 pl-3">
        <span class="text-fg-muted">Columns</span>
        <Button
          size="sm"
          variant="quiet"
          aria-label="Reset columns"
          title="Restore default columns, widths and order"
          aria-disabled={!changed}
          class="aria-disabled:pointer-events-none aria-disabled:opacity-50"
          onclick={() => {
            if (!changed) return;
            reset();
            announcement = 'Default columns, widths and order restored.';
          }}>Reset</Button
        >
      </div>
      <div class="relative shrink-0 px-1.5">
        <span id={prefix + '-move'} class="sr-only">Drag or use arrow keys to reorder columns.</span>
        <span class="sr-only" role="status">{announcement}</span>
        {#each fixed as id (id)}
          <div class="flex items-center gap-1">
            <span class="size-ui-sm"></span>
            {@render visibility(id)}
          </div>
        {/each}
      </div>
      <Sortable.Root
        items={movable}
        key={(id) => id}
        onReorder={reorder}
        ariaLabel="Reorder columns"
        containerClass="min-h-0"
        class="px-1.5 pb-1.5"
      >
        {#snippet item(id, index)}
          <Sortable.Item item={id} class="flex items-center gap-1 rounded-sm pr-1.5 hover:bg-element-hover">
            <Sortable.Handle item={id}>
              <button
                type="button"
                class="grid size-ui-sm cursor-grab place-items-center rounded-sm text-fg-muted hover:text-fg active:cursor-grabbing"
                aria-label="Move {label(id)}"
                aria-describedby={prefix + '-move'}
                title="Drag or use arrow keys to move {label(id)}"
                onkeydown={(event) => move(event, index)}
              >
                <GripVertical class="size-3.5" aria-hidden="true" />
              </button>
            </Sortable.Handle>
            {@render visibility(id)}
          </Sortable.Item>
        {/snippet}
      </Sortable.Root>
    {/if}
  </Popover.Content>
</Popover.Root>
