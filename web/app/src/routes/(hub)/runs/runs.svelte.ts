import { createQuery, type CreateQueryResult } from '@tanstack/svelte-query';
import { createContext, untrack } from 'svelte';

import { afterNavigate, goto } from '$app/navigation';
import { page } from '$app/state';
import { queryClient } from '$lib/api/client';
import { AcquisitionStatus, type AcquisitionSummary } from '$lib/api/generated';
import { queries } from '$lib/api/queries';
import { isLive } from '$lib/models/acquisition';
import type { ChoiceLabel, FilterSource } from '$lib/ui/filters/filters';
import { distinctLabels } from '$lib/ui/labels';
import { Prefs } from '$lib/ui/prefs';
import { useHub } from '$lib/ui/shell/context';
import { displayName } from '@voxel/kit/format';

import { detailMin, listMin, RUNS } from './navigation';
import {
  acquisitionQuery,
  canSort,
  fieldLabels,
  filterSpec,
  filterSummary,
  parseQuery,
  searchOptions,
  searchTerm,
  serializeQuery,
  withFilters,
  type Choices,
  type Field,
  type RunsQuery
} from './query';

const statuses = new Map(Object.values(AcquisitionStatus).map((id) => [id, displayName(id)]));

// A new query fetches on its own. If the feed advances during a request, refresh once
// after it finishes so frequent updates cannot keep cancelling a slow page.
export function refreshOnChange(
  query: Pick<CreateQueryResult<unknown, unknown>, 'isEnabled' | 'isFetching' | 'refetch'>,
  key: () => string | undefined,
  revision: () => string | number
) {
  let current: string | undefined;
  let seen = $state<string | number>();
  $effect(() => {
    const next = key();
    const latest = revision();
    if (next === undefined || next !== current) {
      current = next;
      seen = latest;
      return;
    }
    if (latest === seen || !query.isEnabled || query.isFetching) return;
    const timer = setTimeout(() => {
      seen = latest;
      void query.refetch();
    }, 150);
    return () => clearTimeout(timer);
  });
  // Wait for the latest rows before applying live progress.
  return () => seen === revision() && !query.isFetching;
}

export const [useRuns, provideRuns] = createContext<RunListState>();

/** Lives for the lifetime of the list, including full-page navigation. */
export class RunListState {
  readonly #hub = useHub();
  // Changing the selected run or its section leaves the list query and cursor intact.
  readonly #search = $derived(page.url.search);
  readonly query = $derived(parseQuery(new URLSearchParams(this.#search)));
  readonly queryString = $derived(serializeQuery(this.query));

  readonly listHref = $derived(RUNS.base + this.queryString);
  readonly selected = $derived(page.params.runId ?? '');
  width = $state(0);
  rem = $state(14);
  readonly room = $derived(this.width / this.rem);
  readonly wide = $derived(this.room >= listMin + detailMin);
  #expanded = $state('');
  readonly visible = $derived(!this.selected || (this.wide && this.#expanded !== this.selected));

  expand = () => {
    this.#expanded = this.selected;
  };

  back = () => {
    this.#expanded = '';
    if (!this.wide) void goto(this.listHref, { replaceState: true, noScroll: true, keepFocus: true });
  };

  #replace(query: RunsQuery) {
    const search = serializeQuery(query);
    if (search === this.queryString) return;
    void goto(page.url.pathname + search + page.url.hash, { keepFocus: true, noScroll: true, replaceState: true });
  }

  setSort(id: string, desc: boolean) {
    if (canSort(id)) this.#replace({ ...this.query, sort: id, desc });
  }
  setFilters = (changes: Record<string, string[]>) => this.#replace(withFilters(this.query, changes));
  clearFilters = () => this.#replace({ ...this.query, search: '', filters: {} });

  readonly pageSize = Prefs.pageSize(RUNS.preferenceKey);
  // Resolve date bounds once per search, sort and page size. The cursor requires
  // those exact bounds even when browsing past midnight.
  #start() {
    return { query: acquisitionQuery(this.query, this.pageSize.get()), cursors: [] as string[] };
  }
  #pages = $derived(this.#start());
  readonly pageNumber = $derived(this.#pages.cursors.length + 1);
  readonly hasPrevious = $derived(this.pageNumber > 1);
  readonly #request = $derived.by(() => {
    const { query, cursors } = this.#pages;
    return cursors.length ? { ...query, cursor: cursors.at(-1) } : query;
  });

  get hasNext() {
    return !!this.result.data?.next_cursor;
  }
  prefetchNext() {
    const cursor = this.result.data?.next_cursor;
    // The visible query handles errors if the user actually advances.
    if (cursor) void queryClient.query(queries.acquisitions({ ...this.#pages.query, cursor })).catch(() => {});
  }
  nextPage = () => {
    const cursor = this.result.data?.next_cursor;
    if (cursor) this.#pages = { ...this.#pages, cursors: [...this.#pages.cursors, cursor] };
  };
  previousPage = () => {
    if (this.pageNumber === 2) this.firstPage();
    else if (this.hasPrevious) this.#pages = { ...this.#pages, cursors: this.#pages.cursors.slice(0, -1) };
  };
  firstPage = () => {
    this.#pages = this.#start();
  };

  #now = $state(new Date());
  readonly day = $derived(this.#now.toDateString());
  readonly #period = $derived(this.query.filters.started?.[0]);
  readonly result;
  readonly #current;
  readonly #listRevision = $derived(
    this.#hub.acquisitionListRevision(this.query.filters.station, this.query.sort === 'volumes')
  );

  readonly items = $derived.by(() => this.result.data?.items ?? []);
  completed(row: AcquisitionSummary) {
    if (this.pageNumber !== 1 || !isLive(row) || !this.result.isSuccess || !this.#current()) return row.completed;
    const progress = this.#hub.acquisitionProgress(row.station_id);
    return progress?.id === row.id && progress.revision > row.revision ? progress.completed : row.completed;
  }

  instrumentName(row: AcquisitionSummary) {
    const station = this.#hub.stations.find((s) => s.id === row.station_id);
    return station?.instruments.find((i) => i.id === row.instrument)?.name ?? row.instrument_name ?? row.instrument;
  }
  readonly stations = $derived(distinctLabels(this.#hub.stations.map((s) => [s.id, s.name])));
  readonly #live = $derived(this.pageNumber === 1 && this.items.some(isLive));
  readonly asOf = $derived.by(() => (this.pageNumber === 1 ? this.#now : new Date(this.result.dataUpdatedAt)));

  readonly summary = $derived(this.items.find((item) => item.id === this.selected));
  readonly outside = $derived.by(() => !!this.selected && !this.summary && this.result.isSuccess);

  constructor() {
    // Expansion follows this run across its tabs, and ends when the selected run changes.
    afterNavigate(() => {
      if (this.#expanded !== this.selected) this.#expanded = '';
    });
    this.result = createQuery(() => ({
      ...queries.acquisitions(this.#request),
      // Keep cursor pages for Previous. Leaving page one ends its live subscription,
      // so returning always reads a fresh first page. Expanding only hides the table.
      gcTime: this.pageNumber === 1 ? 0 : undefined,
      enabled: this.visible && this.#hub.recordsReady
    }));
    this.#current = refreshOnChange(
      this.result,
      () => (this.pageNumber === 1 && (this.result.isEnabled || this.result.data) ? this.queryString : undefined),
      () => this.#listRevision
    );
    $effect(() => {
      if (this.visible) untrack(() => this.#tick());
    });
    $effect(() => {
      if (this.visible) return this.#scheduleClock();
    });
  }

  #tick() {
    const previous = this.#now;
    this.#now = new Date();
    if (this.pageNumber !== 1 || !this.#period) return;
    const changed =
      this.#period === 'last24'
        ? Math.floor(previous.getTime() / 60_000) !== Math.floor(this.#now.getTime() / 60_000)
        : previous.toDateString() !== this.day;
    if (changed) this.firstPage();
  }

  #scheduleClock() {
    // Idle lists only need a new clock when the local date changes.
    const midnight = new Date(this.#now).setHours(24, 0, 0, 0);
    const now = Date.now();
    let interval = midnight - now;
    if (this.#live) interval = Math.min(interval, 15_000);
    if (this.pageNumber === 1 && this.#period === 'last24') interval = Math.min(interval, 60_000 - (now % 60_000));
    const timer = setTimeout(() => this.#tick(), Math.max(0, interval));
    return () => clearTimeout(timer);
  }
}

/** Directory queries and suggestions shared by the filter bar and column menus. */
export class RunFilters implements FilterSource<Field> {
  readonly #list: RunListState;
  readonly #hub = useHub();
  readonly #filterNames;
  readonly choice;
  constructor(list: RunListState, status: ChoiceLabel) {
    this.#list = list;
    this.choice = (field: Field) => (field === 'status' ? status : undefined);
    this.#filterNames = createQuery(() =>
      queries.sampleNames(list.visible ? (list.query.filters.sample ?? []).filter((id) => id !== 'none') : [])
    );
  }

  label = (field: Field) => fieldLabels[field];
  editor = (field: Field) => filterSpec(this.#choices, field);
  summary = (field: Field, chosen: string[], short?: boolean) => filterSummary(this.#choices, field, chosen, short);
  suggestions = (draft: string) =>
    searchOptions(this.#choices, this.#list.query.filters, draft, this.#list.query.search);

  #directory = $state<'operator' | 'sample' | 'both'>();
  #sampleTerm = $state('');
  readonly #people = createQuery(() => ({
    ...queries.people(),
    enabled: this.#directory === 'operator' || this.#directory === 'both'
  }));
  readonly #samples = createQuery(() => ({
    ...queries.samples({ q: this.#sampleTerm, limit: 30 }),
    enabled: this.#directory === 'sample' || this.#directory === 'both'
  }));
  readonly sampleSearchFailed = $derived(this.#samples.isEnabled && this.#samples.isError);
  readonly #choices: Choices = $derived.by(() => ({
    status: statuses,
    station: this.#list.stations,
    instrument: distinctLabels(this.#hub.stations.flatMap((s) => s.instruments.map((i) => [i.id, i.name] as const))),
    operator: distinctLabels([
      ...this.#list.items.map((item) => [item.operator_id, item.operator] as const),
      ...(this.#people.data ?? []).map(({ id, name }) => [id, name] as const)
    ]),
    sample: distinctLabels([
      ['none', 'No sample'],
      ...this.#list.items.flatMap((item) => item.samples.map(({ id, name }) => [id, name] as const)),
      ...(this.#samples.data ?? []).map(({ id, name }) => [id, name] as const),
      ...Object.entries(this.#filterNames.data ?? {})
    ])
  }));

  // Only search the directories while a picker is open.
  lookup = (field: Field | undefined, term: string) => {
    if (!field) ({ field, term } = searchTerm(term, this.#list.query.search));
    if (field && field !== 'operator' && field !== 'sample') return;
    const timer = setTimeout(
      () => {
        if (field !== 'operator') this.#sampleTerm = term;
        this.#directory = field ?? 'both';
      },
      term ? 180 : 0
    );
    return () => {
      clearTimeout(timer);
      // Keep the last result available for filter labels after the picker closes.
      this.#directory = undefined;
    };
  };
}
