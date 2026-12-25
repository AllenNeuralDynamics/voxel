import { createQuery } from '@tanstack/svelte-query';
import { createContext, tick } from 'svelte';

import { goto } from '$app/navigation';
import { page } from '$app/state';
import { queryClient } from '$lib/api/client';
import type { SampleDetail } from '$lib/api/generated';
import { queries } from '$lib/api/queries';
import type { FilterSource, FilterSpec, SearchOption } from '$lib/ui/filters/filters';
import { distinctLabels, summarizeLabels } from '$lib/ui/labels';
import { Prefs } from '$lib/ui/prefs';
import { useHub } from '$lib/ui/shell/context';

import {
  SAMPLES,
  fields,
  headings,
  parseQuery,
  queryString,
  request,
  samplePath,
  withFilters,
  type DirectoryQuery,
  type Field
} from './navigation';

export const [useSamples, provideSamples] = createContext<SampleDirectory>();

export const sidebar = { min: 22, default: 24, max: 32, notebookMin: 28 };

export type SampleAction =
  | { kind: 'new'; name?: string }
  | { kind: 'derive' | 'edit' | 'archive' | 'link' | 'procedure'; sample: SampleDetail };

export class SampleDirectory {
  dialog = $state.raw<SampleAction>();
  readonly #hub = useHub();
  readonly #search = $derived(page.url.search);
  readonly query = $derived(parseQuery(this.#search));
  readonly search = $derived(queryString(this.query));
  readonly selected = $derived(page.params.sampleId ?? '');
  readonly record = createQuery(() => ({
    ...queries.sample(this.selected),
    enabled: !!this.selected
  }));

  width = $state(0);
  rem = $state(14);
  readonly wide = $derived(this.width / this.rem >= sidebar.min + sidebar.notebookMin);
  #hidden = $state(false);
  #drawer = $state(false);
  readonly visible = $derived(!this.selected || (this.wide ? !this.#hidden : this.#drawer));
  readonly docked = $derived(this.wide && this.visible);
  readonly overlay = $derived(!this.wide && this.visible && !!this.selected);

  constructor() {
    // A temporary drawer never changes the desktop sidebar preference.
    $effect(() => {
      if (this.wide || !this.selected) this.#drawer = false;
    });
  }

  show = () => {
    if (this.wide) this.#hidden = false;
    else this.#drawer = true;
  };
  hide = () => {
    if (this.wide) this.#hidden = true;
    else this.#drawer = false;
  };

  notebook?: HTMLElement;
  focusNotebook = () => {
    // The notebook is inert until the narrow directory drawer closes.
    if (this.overlay) this.hide();
    void tick().then(() => this.notebook?.focus({ preventScroll: true }));
  };

  href = (id: string) => samplePath(id, this.search);

  #replace(query: DirectoryQuery) {
    const search = queryString(query);
    if (search !== this.search)
      void goto(page.url.pathname + search, { keepFocus: true, noScroll: true, replaceState: true });
  }

  setSort(sort: DirectoryQuery['sort'], desc: boolean) {
    this.#replace({ ...this.query, sort, desc });
  }
  filter = (changes: Record<string, string[]>) => this.#replace(withFilters(this.query, changes));
  clear = () => this.#replace({ ...this.query, search: '', filters: {} });

  readonly pageSize = Prefs.pageSize(SAMPLES.preferenceKey);
  // Keep cursors between records, but start over when the query or page size changes.
  #pages = $derived({ query: this.query, limit: this.pageSize.get(), cursors: [] as string[] });
  #page(cursor?: string) {
    return queries.sampleDirectory(request(this.#pages.query, this.#pages.limit, cursor));
  }
  readonly pageNumber = $derived(this.#pages.cursors.length + 1);
  readonly hasPrevious = $derived(this.pageNumber > 1);
  readonly result = createQuery(() => ({
    ...this.#page(this.#pages.cursors.at(-1)),
    enabled: this.visible && this.#hub.recordsReady
  }));
  readonly items = $derived(this.result.data?.items ?? []);
  readonly summary = $derived(this.items.find((item) => item.id === this.selected));
  readonly hasNext = $derived(!!this.result.data?.next_cursor);
  prefetchNext() {
    const cursor = this.result.data?.next_cursor;
    if (cursor) void queryClient.query(this.#page(cursor)).catch(() => {});
  }
  nextPage = () => {
    const cursor = this.result.data?.next_cursor;
    if (cursor) this.#pages = { ...this.#pages, cursors: [...this.#pages.cursors, cursor] };
  };
  previousPage = () => {
    this.#pages = { ...this.#pages, cursors: this.#pages.cursors.slice(0, -1) };
  };
  firstPage = () => {
    this.#pages = { ...this.#pages, cursors: [] };
  };
}

export class SampleFilters implements FilterSource<Field> {
  readonly #list: SampleDirectory;
  readonly #selected;
  constructor(list: SampleDirectory) {
    this.#list = list;
    this.#selected = createQuery(() => queries.sampleNames(list.query.filters.parent ?? []));
  }
  readonly #types = createQuery(() => queries.metadataTypes('sample'));
  #term = $state<string>();
  readonly #parents = createQuery(() => ({
    ...queries.samples({ q: this.#term, limit: 30 }),
    enabled: this.#term !== undefined
  }));
  lookup = (field: Field | undefined, term: string) => {
    if (field !== 'parent') return;
    const timer = setTimeout(() => (this.#term = term), term ? 180 : 0);
    return () => {
      clearTimeout(timer);
      this.#term = undefined;
    };
  };
  readonly #choices = $derived.by(() => ({
    type: new Map(this.#types.data?.map((t) => [t.id, t.name])),
    parent: distinctLabels([
      ...(this.#parents.data ?? []).map(({ id, name }): [string, string] => [id, name]),
      ...Object.entries(this.#selected.data ?? {})
    ]),
    runs: new Map([
      ['yes', 'With runs'],
      ['no', 'Without runs']
    ])
  }));
  label = (field: Field) => headings[field];
  editor = (field: Field): FilterSpec | undefined => {
    return {
      kind: 'choices',
      options: this.#choices[field],
      searchable: field === 'parent',
      keepOrder: field === 'runs'
    };
  };
  summary = (field: Field, chosen: string[], short = false) => summarizeLabels(this.#choices[field], chosen, short);
  suggestions = (text: string): SearchOption<Field>[] => {
    const term = text.trim().toLowerCase();
    const values = this.#list.query.filters;
    const options: SearchOption<Field>[] = term ? [{ field: 'q', label: text.trim(), next: [text.trim()] }] : [];
    for (const field of fields.toSorted((a, b) => Number(!!values[b]) - Number(!!values[a]))) {
      const label = this.label(field);
      if (label.toLowerCase().includes(term)) options.push({ field, label });
      if (!term || field === 'parent') continue;
      for (const [id, name] of this.#choices[field]) {
        if (!name.toLowerCase().includes(term) || values[field]?.includes(id)) continue;
        options.push({ field, label: name, next: field === 'runs' ? [id] : [...(values[field] ?? []), id] });
      }
    }
    return options;
  };
}
