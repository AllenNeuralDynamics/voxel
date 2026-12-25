import { AcquisitionSort, AcquisitionStatus, type AcquisitionsListData } from '$lib/api/generated';
import type { FilterSpec, SearchOption } from '$lib/ui/filters/filters';
import { summarizeLabels } from '$lib/ui/labels';

export const fieldLabels = {
  status: 'Status',
  started: 'Started',
  sample: 'Sample',
  station: 'Station',
  instrument: 'Instrument',
  operator: 'Operator',
  run: 'Run',
  duration: 'Duration',
  volumes: 'Volumes'
};
export type Field = keyof typeof fieldLabels;
const filters = ['status', 'started', 'sample', 'station', 'instrument', 'operator'] as const;
type Filter = (typeof filters)[number];
type Choice = Exclude<Filter, 'started'>;
export type Choices = Record<Choice, ReadonlyMap<string, string>>;
type AcquisitionQuery = NonNullable<AcquisitionsListData['query']>;
type Values = Pick<AcquisitionQuery, Choice> & { started?: string[] };

export interface RunsQuery {
  sort: AcquisitionSort;
  desc: boolean;
  search: string;
  filters: Values;
}

const sorts = Object.values(AcquisitionSort);
const statuses = Object.values(AcquisitionStatus);
const periods = new Map([
  ['today', 'Today'],
  ['yesterday', 'Yesterday'],
  ['last24', 'Last 24 hours'],
  ['last7', 'Last 7 days'],
  ['last30', 'Last 30 days']
]);

export const canFilter = (id: string): id is Filter => filters.some((field) => field === id);
export const canSort = (id: string): id is AcquisitionSort => sorts.some((field) => field === id);

export function filterSpec(choices: Choices, field: Field): FilterSpec | undefined {
  if (field === 'started') return { kind: 'date', presets: periods };
  if (!canFilter(field)) return;
  return {
    kind: 'choices',
    options: choices[field],
    keepOrder: field === 'status',
    searchable: field === 'sample' || field === 'operator'
  };
}

const calendarDays = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

export function filterSummary(choices: Choices, field: Field, chosen: string[], short = false) {
  const [min, max] = chosen;
  if (field === 'started') {
    if (periods.has(min)) return periods.get(min)!;
    const start = Date.parse(min + 'T00:00:00');
    const end = Date.parse(max + 'T00:00:00');
    if (start <= end) return calendarDays.formatRange(start, end).replace(/\s*–\s*/g, '–');
    const bound = min ? start : end;
    return (min ? '≥ ' : '≤ ') + (Number.isFinite(bound) ? calendarDays.format(bound) : min || max);
  }
  const spec = filterSpec(choices, field);
  if (spec?.kind !== 'choices') return '';
  return summarizeLabels(spec.options, chosen, short);
}

// Convert local calendar boundaries to an inclusive start and an exclusive end, including on DST changes.
function dates([from, to]: string[], now: Date) {
  const midnight = (offset: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset);
  switch (from) {
    case 'today':
      return [midnight(0), midnight(1)];
    case 'yesterday':
      return [midnight(-1), midnight(0)];
    case 'last24':
      return [new Date(now.getTime() - 86400000), now];
    case 'last7':
      return [midnight(-6), midnight(1)];
    case 'last30':
      return [midnight(-29), midnight(1)];
    default: {
      const end = new Date(to + 'T00:00:00');
      end.setDate(end.getDate() + 1);
      return [new Date(from + 'T00:00:00'), end];
    }
  }
}

export function acquisitionQuery(
  { sort, desc, search, filters }: RunsQuery,
  limit: number,
  now = new Date()
): AcquisitionQuery {
  const { started, ...choices } = filters;
  const query: AcquisitionQuery = { sort, desc, ...choices, limit };
  if (search) query.q = search;
  if (started) {
    const [from, to] = dates(started, now);
    if (Number.isFinite(from.getTime())) query.started_from = from.toISOString();
    if (Number.isFinite(to.getTime())) query.started_to = to.toISOString();
  }
  return query;
}

// Both pasted links and the filter controls can supply multiple values for a field.
export function withFilters(query: RunsQuery, changes: Record<string, string[]>): RunsQuery {
  const next = { ...query, filters: { ...query.filters } };
  for (const [field, values] of Object.entries(changes)) {
    if (field === 'q') next.search = values[0]?.trim() ?? '';
    else if (canFilter(field)) {
      if (field === 'status') next.filters.status = statuses.filter((v) => values.includes(v));
      else if (field === 'started') next.filters.started = values.slice(0, 2);
      else next.filters[field] = [...new Set(values.filter(Boolean))];
      if (!next.filters[field]?.some(Boolean)) delete next.filters[field];
    }
  }
  return next;
}

export function parseQuery(params: URLSearchParams): RunsQuery {
  const key = params.get('sort') ?? '-started';
  const id = key.replace(/^-/, '');
  const order = canSort(id) ? { sort: id, desc: key.startsWith('-') } : { sort: AcquisitionSort.STARTED, desc: true };
  const fields = Object.fromEntries([...new Set(params.keys())].map((field) => [field, params.getAll(field)]));
  return withFilters({ ...order, search: '', filters: {} }, fields);
}

export function serializeQuery({ sort, desc, search, filters }: RunsQuery) {
  const params = new URLSearchParams();
  for (const [field, values] of Object.entries(filters)) for (const value of values) params.append(field, value);
  if (search) params.set('q', search);
  if (sort !== 'started' || !desc) params.set('sort', (desc ? '-' : '') + sort);
  return params.size ? '?' + params : '';
}

export function searchTerm(draft: string, previous: string) {
  const raw = (previous && draft.startsWith(previous + ' ') ? draft.slice(previous.length + 1) : draft).trim();
  const match = /^([a-z]+)\s*:\s*(.*)$/i.exec(raw);
  const field = filters.find((id) => id === match?.[1].toLowerCase());
  return { field, term: field && match ? match[2] : raw };
}

export function searchOptions(
  choices: Choices,
  values: Values,
  draft: string,
  previous: string
): SearchOption<Field>[] {
  const text = draft.trim();
  const fields = filters.map((field) => ({ field, label: fieldLabels[field] }));
  if (!text) return [...fields.filter(({ field }) => values[field]), ...fields.filter(({ field }) => !values[field])];
  const { field: scope, term } = searchTerm(text, previous);
  const needle = term.toLowerCase();
  const options: SearchOption<Field>[] = [{ field: 'q', label: text, next: [text] }];
  for (const { field, label } of fields) {
    if (scope && scope !== field) continue;
    if (scope || field.includes(needle)) options.push({ field, label });
  }
  for (const field of filters) {
    if (scope && scope !== field) continue;
    for (const [id, label] of field === 'started' ? periods : choices[field]) {
      if (values[field]?.some((value) => value === id)) continue;
      if (!label.toLowerCase().includes(needle) && id.toLowerCase() !== needle) continue;
      const next = field === 'started' ? [id] : [...(values[field] ?? []), id];
      options.push({ field, label, next });
      if (options.length >= 13) return options;
    }
  }
  return options;
}
