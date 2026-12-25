<script lang="ts" generics="T extends RowData">
  import { FlexRender, type Header, type RowData } from '@tanstack/svelte-table';
  import type { Snippet } from 'svelte';
  import type { HTMLAttributes } from 'svelte/elements';

  import { resizePair } from './sizing';
  import type { features, Grid, SetColumnWidth } from './table';

  type TableHeader = Header<typeof features, T>;

  interface Props {
    label: string;
    table: Grid<T>;
    rem: number;
    onkeydown?: (event: KeyboardEvent) => void;
    rowProps: (row: T) => HTMLAttributes<HTMLTableRowElement>;
    columnMenu?: Snippet<[TableHeader['column'], number, SetColumnWidth]>;
    empty: Snippet;
  }
  let { label, table, rem, onkeydown, rowProps, columnMenu, empty }: Props = $props();
  const rows = $derived(table.getRowModel().rows);
  let scrolled = $state(false);
  const drag = $derived(table.atoms.columnResizing.get());
  const resizing = $derived(drag.isResizingColumn);
  const offset = $derived(resizing ? resizePair(table.getColumn(resizing)!, drag.deltaOffset ?? 0)?.delta : 0);
  // The rows are one Tab stop. Shift+Tab from a row enters the header, where
  // Tab reaches each column menu and resize control. Down returns to the rows.
  const helpId = $props.id();
  let headerFocused = $state(false);
  const headerStop = $derived(headerFocused || !rows.length ? 0 : -1);

  function setWidth(column: TableHeader['column'], pixels?: number) {
    if (pixels === undefined) column.resetSize();
    else table.setColumnSizing((previous) => ({ ...previous, [column.id]: pixels }));
  }

  function resize(event: KeyboardEvent, column: TableHeader['column']) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    setWidth(column, column.getSize() + (event.key === 'ArrowRight' ? rem : -rem));
  }
</script>

<div
  class="relative min-h-0 flex-1 overflow-auto"
  style:scroll-padding-inline-start="{table.getStartTotalSize()}px"
  onscroll={(event) => (scrolled = event.currentTarget.scrollLeft > 0)}
>
  <span id={helpId} class="sr-only">Use the arrow keys to move between rows. Shift+Tab reaches column controls.</span>
  <table
    role="grid"
    {onkeydown}
    aria-describedby={helpId}
    aria-label={label}
    style:width="{table.getTotalSize()}px"
    style:--drag-offset="{offset ?? 0}px"
    class:scrolled
    class:resizing={!!resizing}
    class="min-w-full table-fixed border-separate border-spacing-0 text-sm tabular-nums"
  >
    <thead
      class="sticky top-0 z-10 bg-pane"
      onfocusin={() => (headerFocused = true)}
      onfocusout={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) headerFocused = false;
      }}
    >
      {#each table.getHeaderGroups() as group (group.id)}
        <tr>
          {#each group.headers as header, index (header.id)}
            {@const column = header.column}
            {@const next = group.headers[index + 1]?.column}
            {@const active = column.getIsSorted()}
            {@const pinned = column.getIsPinned() === 'start'}
            {@const compact = header.getSize() < 7 * rem}
            <th
              scope="col"
              class:compact
              class:dragging={resizing === column.id}
              style:width="{header.getSize()}px"
              class:pinned
              style:inset-inline-start={pinned ? column.getStart('start') + 'px' : undefined}
              aria-sort={active ? (active === 'desc' ? 'descending' : 'ascending') : undefined}
            >
              {#if columnMenu}
                {@render columnMenu(column, headerStop, (width) => setWidth(column, width))}
              {:else}
                <FlexRender {header} />
              {/if}
              {#if column.getCanResize() && next?.getCanResize()}
                {@const label = column.columnDef.header + ' and ' + next.columnDef.header}
                <button
                  type="button"
                  class="resize"
                  tabindex={headerStop}
                  aria-label="Resize {label}"
                  title="Resize {label}. Drag or use arrow keys. Double-click for Auto."
                  onmousedown={(event) => {
                    if (event.button !== 0) return;
                    event.preventDefault();
                    header.getResizeHandler()(event);
                  }}
                  ontouchstart={header.getResizeHandler()}
                  ondblclick={() => setWidth(column)}
                  onkeydown={(e) => resize(e, column)}
                  onclick={(e) => {
                    if (e.detail === 0) setWidth(column);
                  }}
                ></button>
              {/if}
            </th>
          {/each}
        </tr>
      {/each}
    </thead>
    <tbody>
      {#each rows as row (row.id)}
        <tr {...rowProps(row.original)}>
          {#each row.getVisibleCells() as item (item.id)}
            {@const column = item.column}
            {@const pinned = column.getIsPinned() === 'start'}
            <td
              class:text-right={column.columnDef.meta?.numeric}
              class:dragging={resizing === column.id}
              class:pinned
              style:inset-inline-start={pinned ? column.getStart('start') + 'px' : undefined}
              ><FlexRender cell={item} /></td
            >
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
  {#if !rows.length}{@render empty()}{/if}
</div>

<style>
  th,
  td {
    padding-inline: 0.75rem;
    text-align: left;
    white-space: nowrap;
  }
  th:first-child,
  td:first-child {
    padding-left: var(--inset);
  }
  th:last-child,
  td:last-child {
    padding-right: var(--inset);
  }
  th {
    position: relative;
    height: var(--ui-lg);
    color: var(--fg-muted);
    font-weight: 500;
    --fill: var(--tint);
    border-bottom: 1px solid var(--line-muted);
  }
  th.compact {
    padding-left: 0.375rem;
  }
  /* Kit tints are translucent. Paint the pane beneath them so scrolled cells never show through. */
  th,
  td.pinned {
    background: linear-gradient(var(--fill, transparent), var(--fill, transparent)) var(--pane);
  }
  .pinned {
    position: sticky;
    z-index: 2;
  }
  /* Paint the edge on the cell, independent of the grip's wider hit area. */
  td.dragging:not(.pinned) {
    position: relative;
  }
  th:not(:last-child)::after,
  td.pinned::after,
  td.dragging::after {
    content: '';
    position: absolute;
    inset: 0 0 -1px auto;
    width: 1px;
    background: var(--column-divider, var(--line-faint));
    pointer-events: none;
  }
  .scrolled td.pinned {
    --column-divider: var(--line);
  }
  table:not(.resizing) th:has(.resize:is(:hover, :focus-visible))::after,
  th.dragging::after,
  td.dragging::after {
    background: var(--accent-fg);
  }
  .dragging::after {
    transform: translateX(var(--drag-offset));
    z-index: 3;
  }
  .resize {
    position: absolute;
    right: -0.3rem;
    top: 0;
    height: 100%;
    width: 0.6rem;
    z-index: 1;
    cursor: col-resize;
    touch-action: none;
  }
  td {
    height: var(--ui-lg);
    vertical-align: middle;
    border-bottom: 1px solid var(--line-faint);
  }
  td.text-right {
    text-align: right;
  }
  tbody tr {
    cursor: pointer;
    scroll-margin-top: var(--ui-lg);
    background: var(--fill, transparent);
  }
  tbody tr:hover,
  tbody tr:focus-visible {
    --fill: var(--tint-hover);
  }
  tbody tr[aria-selected='true'] {
    --fill: var(--element-selected);
  }
  tbody tr:focus-visible {
    outline: none;
  }
  @media (forced-colors: active) {
    tbody tr:focus-visible {
      outline: 1px solid Highlight;
      outline-offset: -1px;
    }
  }
</style>
