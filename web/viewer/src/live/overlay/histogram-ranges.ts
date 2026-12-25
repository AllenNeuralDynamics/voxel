import type { SizeRange } from '../../overlay/sizing.ts';

interface Grid extends SizeRange {
  columns: number;
  rows: number;
}

const histogram = { minWidth: 11, width: 16, maxWidth: 28, minHeight: 7.5, height: 9, maxHeight: 14 };

/** Offer balanced grids first, then scroll by whole plots when space runs out. */
export function histogramRanges(count: number, rem: number): Grid[] {
  const ranges: Grid[] = [];
  for (let columns = 1; columns <= count; columns++) {
    const total = Math.ceil(count / columns);
    if (Math.ceil(count / total) !== columns) continue;
    // Overlap adjacent ranges so a resize can cross into the next grid
    // without losing any pointer movement, even with a spanning last plot.
    const maxWidth = (columns === 2 && count % 2 ? 3 * histogram.minWidth + 0.5 : columns * histogram.maxWidth) * rem;
    for (let rows = total; rows >= 1; rows--) {
      ranges.push({
        columns,
        rows,
        min: { width: columns * histogram.minWidth * rem, height: rows * histogram.minHeight * rem },
        ideal: { width: Math.min(maxWidth, columns * histogram.width * rem), height: rows * histogram.height * rem },
        max: {
          width: maxWidth,
          height: (rows === 1 && count > 1 ? 2 * histogram.minHeight + 0.5 : rows * histogram.maxHeight) * rem
        },
        fallback: Math.max(0, count - columns * rows)
      });
    }
  }
  return ranges;
}

export function stripRanges(count: number, rem: number, line: number): Grid[] {
  return [1, count].map((columns) => {
    const rows = count / columns;
    const ideal = { width: 9 * rem * columns, height: line * rows };
    return { columns, rows, ideal, max: ideal, min: { width: 7 * rem, height: line } };
  });
}
