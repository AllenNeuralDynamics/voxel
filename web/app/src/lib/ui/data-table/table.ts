import {
  columnOrderingFeature,
  columnPinningFeature,
  columnResizingFeature,
  columnSizingFeature,
  columnVisibilityFeature,
  rowSortingFeature,
  tableFeatures,
  type SortDirection,
  type RowData,
  type Table
} from '@tanstack/table-core';

export const features = tableFeatures({
  rowSortingFeature,
  columnVisibilityFeature,
  columnOrderingFeature,
  columnPinningFeature,
  columnSizingFeature,
  columnResizingFeature,
  columnMeta: {} as {
    numeric?: boolean;
    sortLabels?: Record<SortDirection, string>;
  }
});

export type Grid<T extends RowData> = Table<typeof features, T>;
/** Omit the pixel width to go back to automatic sizing for this column. */
export type SetColumnWidth = (pixels?: number) => void;
