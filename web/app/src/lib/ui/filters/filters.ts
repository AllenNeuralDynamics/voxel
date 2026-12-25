import type { Snippet } from 'svelte';

export type FilterValues<K extends string> = Partial<Record<K, string[]>>;

export type SearchOption<K extends string> =
  | { field: K; label: string; next?: undefined }
  | { field: K | 'q'; label: string; next: string[] };

export type ChoiceLabel = Snippet<[value: string, label: string]>;

export type FilterSpec =
  | { kind: 'choices'; options: ReadonlyMap<string, string>; keepOrder?: boolean; searchable?: boolean }
  | { kind: 'date'; presets: ReadonlyMap<string, string> };

/** The same field definitions drive the search bar and the column menus. */
export interface FilterSource<K extends string> {
  label: (field: K) => string;
  editor: (field: K) => FilterSpec | undefined;
  lookup?: (field: K | undefined, term: string) => void | (() => void);
  choice?: (field: K) => ChoiceLabel | undefined;
  summary: (field: K, chosen: string[], short?: boolean) => string;
  suggestions: (text: string) => SearchOption<K>[];
}

export function choiceList(spec: Extract<FilterSpec, { kind: 'choices' }>, chosen: string[]) {
  // A selected value may outlive its last match as the data refreshes.
  const options = new Map(spec.options);
  for (const value of chosen) if (!options.has(value)) options.set(value, value);
  if (spec.keepOrder) return [...options];
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  return [...options].sort((a, b) => collator.compare(a[1], b[1]));
}

/** Keep the focused chip in view, even when only the filter count normally fits. */
export function fitFilters(widths: number[], room: number, more: number, focused = -1) {
  if (widths.reduce((sum, width) => sum + width, 0) <= room) return { start: 0, end: widths.length };
  let remaining = room - more;
  let start = 0;
  let end = 0;
  if (focused >= 0) {
    start = focused;
    end = focused + 1;
    remaining -= widths[focused];
    while (start > 0 && widths[start - 1] <= remaining) remaining -= widths[--start];
  }
  while (end < widths.length && widths[end] <= remaining) remaining -= widths[end++];
  return { start, end };
}

/** Return nothing for ordinary text editing and suggestion keys. */
export function chipKey<K extends string>(
  fields: K[],
  chip: K | undefined,
  input: Pick<HTMLInputElement, 'value' | 'selectionStart' | 'selectionEnd'>,
  { key, repeat }: Pick<KeyboardEvent, 'key' | 'repeat'>
) {
  if (!fields.length) return;
  if (!chip || !fields.includes(chip)) {
    const atStart = input.selectionStart === 0 && input.selectionEnd === 0;
    if (key === 'ArrowLeft' && atStart) return { focus: fields.at(-1) };
    if (key === 'Backspace' && !repeat && !input.value) return { focus: fields.at(-1) };
    return;
  }
  const index = fields.indexOf(chip);
  if (key === 'ArrowLeft') return { focus: fields[Math.max(0, index - 1)] };
  if (key === 'ArrowRight') return { focus: fields[index + 1] };
  if (key === 'Escape') return { focus: undefined };
  if (key === 'Enter') return { edit: chip };
  // A held key must never advance from highlighting a chip to removing it.
  if (key === 'Backspace' || key === 'Delete') return repeat ? { focus: chip } : { remove: chip };
}
