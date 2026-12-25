import type { SampleSort, SamplesSearchData } from '$lib/api/generated';
import type { FilterValues } from '$lib/ui/filters/filters';

export const SAMPLES = { base: '/samples', label: 'Samples', preferenceKey: 'samples' } as const;

export function samplePath(id: string, query = '') {
  return SAMPLES.base + '/' + encodeURIComponent(id) + query;
}

export function samplePlaceHref(saved?: string) {
  return saved && /^\/samples(?:\/[\w-]+)?(?:\?[^#]*)?$/.test(saved) ? saved : SAMPLES.base;
}

export const headings = { type: 'Type', parent: 'Parent', runs: 'Runs' };
export type Field = keyof typeof headings;
export const fields = ['type', 'parent', 'runs'] as const;
export type DirectoryQuery = {
  search: string;
  filters: FilterValues<Field>;
  sort: keyof typeof sortOptions;
  desc: boolean;
};

export const sortOptions = {
  last_procedure: { label: 'Last procedure', asc: 'Oldest first', desc: 'Newest first' },
  name: { label: 'Sample name', asc: 'A to Z', desc: 'Z to A' },
  runs: { label: 'Run count', asc: 'Fewest first', desc: 'Most first' }
} satisfies Partial<Record<SampleSort, { label: string; asc: string; desc: string }>>;

export function isSort(id: string): id is DirectoryQuery['sort'] {
  return Object.hasOwn(sortOptions, id);
}

export function withFilters(query: DirectoryQuery, changes: Record<string, string[]>): DirectoryQuery {
  const filters = { ...query.filters };
  for (const field of fields) {
    if (!changes[field]) continue;
    const values = [...new Set(changes[field].filter(Boolean))];
    if (field === 'runs' && (values.length !== 1 || !['yes', 'no'].includes(values[0]))) delete filters.runs;
    else if (values.length) filters[field] = values;
    else delete filters[field];
  }
  return { ...query, search: changes.q ? (changes.q[0]?.trim() ?? '') : query.search, filters };
}

export function parseQuery(search: string): DirectoryQuery {
  const params = new URLSearchParams(search);
  const order = params.get('sort') ?? '-last_procedure';
  const sort = order.replace(/^-/, '');
  return withFilters(
    {
      search: params.get('q')?.trim() ?? '',
      filters: {},
      sort: isSort(sort) ? sort : 'last_procedure',
      desc: !isSort(sort) || order.startsWith('-')
    },
    Object.fromEntries(fields.map((field) => [field, params.getAll(field)]))
  );
}

export function queryString(query: DirectoryQuery) {
  const params = new URLSearchParams();
  if (query.search) params.set('q', query.search);
  for (const field of fields) for (const value of query.filters[field] ?? []) params.append(field, value);
  if (query.sort !== 'last_procedure' || !query.desc) params.set('sort', (query.desc ? '-' : '') + query.sort);
  return params.size ? '?' + params : '';
}

export function request(
  { search, sort, desc, filters }: DirectoryQuery,
  limit: number,
  cursor?: string
): SamplesSearchData['query'] {
  return {
    q: search || undefined,
    type_id: filters.type,
    parent: filters.parent,
    has_runs: filters.runs ? filters.runs[0] === 'yes' : undefined,
    sort,
    desc,
    cursor,
    limit
  };
}
