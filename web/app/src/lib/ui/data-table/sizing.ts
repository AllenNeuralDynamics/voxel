import {
  functionalUpdate,
  type Column,
  type ColumnDef,
  type ColumnDef_ColumnSizing,
  type ColumnSizingState,
  type ColumnVisibilityState,
  type RowData,
  type Updater
} from '@tanstack/table-core';
import { getDefaultColumnSizingColumnDef } from '@tanstack/table-core/static-functions';

import type { features, Grid } from './table.ts';

const defaults = getDefaultColumnSizingColumnDef();

function limits({ minSize, maxSize }: ColumnDef_ColumnSizing) {
  return { min: minSize ?? defaults.minSize, max: maxSize ?? defaults.maxSize };
}

// Both the drag guide and the committed width must respect the two columns' limits.
// The last column's menu uses the divider on its left.
export function resizePair<T extends RowData>(column: Column<typeof features, T>, offset: number) {
  const columns = column.table.getVisibleLeafColumns();
  const neighbor = columns[column.getIndex() + (column.getIsLastColumn() ? -1 : 1)];
  if (!neighbor) return;
  const size = column.getSize();
  const other = neighbor.getSize();
  const a = limits(column.columnDef);
  const b = limits(neighbor.columnDef);
  const min = Math.max(a.min - size, other - b.max);
  const max = Math.min(a.max - size, other - b.min);
  return { neighbor, delta: Math.max(min, Math.min(max, offset)) };
}

interface SizingOptions {
  width: number;
  rem: number;
  visibility: ColumnVisibilityState;
  weights?: Record<string, number>;
}

// Fit visible leaf definitions with explicit IDs. Below their combined default
// width the table scrolls. Saved weights use rem so they survive text scaling.
export function proportionalSizing<T extends RowData>(
  columns: readonly ColumnDef<typeof features, T>[],
  { width, rem, visibility, weights }: SizingOptions
) {
  let pending = columns.flatMap((column) => {
    const { id, size = defaults.size } = column;
    if (!id || visibility[id] === false) return [];
    return [{ id, size, weight: weights?.[id] ?? size / rem, ...limits(column) }];
  });
  const columnSizing: ColumnSizingState = {};
  let room = Math.max(
    Math.floor(width),
    pending.reduce((sum, c) => sum + c.size, 0)
  );
  let scale = 1;
  // Once a column hits a bound, divide the remaining space among the others.
  while (pending.length) {
    scale = room / pending.reduce((sum, c) => sum + c.weight, 0);
    let used = 0;
    for (const c of pending) {
      columnSizing[c.id] = Math.min(c.max, Math.max(c.min, scale * c.weight));
      used += columnSizing[c.id];
    }
    if (Math.abs(used - room) < 0.001) break;
    const bound = used > room ? 'min' : 'max';
    pending = pending.filter((c) => {
      if (columnSizing[c.id] !== c[bound]) return true;
      room -= c[bound];
      return false;
    });
  }

  function resize(table: Grid<T>, update: Updater<ColumnSizingState>) {
    const next = functionalUpdate(update, columnSizing);
    const column = table.getVisibleLeafColumns().find(({ id }) => next[id] !== columnSizing[id]);
    if (!column) return weights;
    const target = next[column.id];
    const pair = resizePair(column, target === undefined ? 0 : target - column.getSize());
    if (!pair) return weights;
    const { neighbor, delta } = pair;
    const result = { ...weights };
    if (target === undefined) {
      delete result[column.id];
      delete result[neighbor.id];
    } else {
      if (!delta) return weights;
      result[column.id] = (column.getSize() + delta) / scale;
      result[neighbor.id] = (neighbor.getSize() - delta) / scale;
    }
    return Object.keys(result).length ? result : undefined;
  }
  return { columnSizing, resize };
}
