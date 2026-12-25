import {
  createColumnHelper,
  type CellContext,
  type ColumnOrderState,
  type ColumnVisibilityState
} from '@tanstack/table-core';

import type { AcquisitionSummary } from '$lib/api/generated';

import { runTitle } from '../../../lib/ui/acquisition.ts';
import { features } from '../../../lib/ui/data-table/table.ts';
import { canSort, fieldLabels, type Field } from './query.ts';

export const tableOptions = {
  features,
  manualSorting: true,
  enableMultiSort: false,
  enableSortingRemoval: false
} as const;

// The same query and column preferences survive both presentations.
export const defaultVisibility: ColumnVisibilityState = {
  station: false,
  operator: false
};
export const pinning = { start: ['run'], end: [] };

const helper = createColumnHelper<typeof features, AcquisitionSummary>();
type Cells = Record<Field, (row: AcquisitionSummary) => unknown>;

// Reserve room for the planned count before the first volume finishes.
export function volumeWidth(items: readonly AcquisitionSummary[]) {
  const count = items.reduce((max, run) => Math.max(max, run.visits, run.completed), 0);
  return 6.75 + Math.max(0, count.toLocaleString().length - 4);
}

export function runColumns(rem: number, volumes: number, cells: Cells) {
  // The default width is the compact, readable size and the initial weight.
  // Dragging may trade some of that space for a wider neighbor.
  function size(base: number, min: number, max = Infinity) {
    return { size: base * rem, minSize: min * rem, maxSize: max * rem };
  }
  function heading(id: Field) {
    return {
      id,
      header: fieldLabels[id],
      enableSorting: canSort(id),
      cell: ({ row }: CellContext<typeof features, AcquisitionSummary, unknown>) => cells[id](row.original),
      sortDescFirst: id !== 'run'
    };
  }
  return helper.columns([
    helper.accessor(runTitle, { ...heading('run'), ...size(13, 9), enableHiding: false }),
    helper.accessor('status', { ...heading('status'), ...size(7, 5.5, 16) }),
    helper.accessor('started_at', {
      ...heading('started'),
      ...size(9, 7),
      enableHiding: false,
      meta: { sortLabels: { desc: 'Newest', asc: 'Oldest' } }
    }),
    helper.accessor('completed', {
      ...heading('volumes'),
      ...size(volumes, 5.5, volumes + 6),
      enableHiding: false,
      meta: { numeric: true, sortLabels: { desc: 'Most', asc: 'Fewest' } }
    }),
    helper.accessor('samples', { ...heading('sample'), ...size(8, 5.5) }),
    helper.accessor('station_id', { ...heading('station'), ...size(7, 5.5) }),
    helper.accessor('instrument', { ...heading('instrument'), ...size(8, 5.5) }),
    helper.accessor('operator', { ...heading('operator'), ...size(7, 5.5) }),
    helper.accessor('ended_at', {
      ...heading('duration'),
      ...size(7, 5.5),
      meta: { numeric: true, sortLabels: { desc: 'Longest', asc: 'Shortest' } }
    })
  ]);
}

export interface Layout {
  columnOrder?: ColumnOrderState;
  columnVisibility?: ColumnVisibilityState;
  weights?: Record<string, number>;
}
