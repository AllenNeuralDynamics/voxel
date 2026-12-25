import { mutationOptions, queryOptions, type QueryKey, type QueryKeyWithDataTag } from '@tanstack/svelte-query';

import { api, queryClient } from './client';
import type {
  AcquisitionsListData,
  LogPage,
  MetadataSchemaRef,
  SamplesListData,
  SamplesSearchData,
  StationSample
} from './generated';
import {
  acquisitionsGetQueryKey,
  acquisitionsListOptions,
  acquisitionsLogQueryKey,
  folderLayoutsListOptions,
  instrumentsGetOptions,
  instrumentsListOptions,
  metadataSchemasGetOptions,
  metadataSchemasListOptions,
  peopleCreateMutation,
  peopleListOptions,
  proceduresCreateMutation,
  proceduresListOptions,
  procedureTypesListOptions,
  samplesAddParentMutation,
  samplesArchiveMutation,
  samplesCreateMutation,
  samplesGetOptions,
  samplesSearchOptions,
  samplesListOptions,
  samplesNamesOptions,
  samplesUpdateMutation,
  stationPeopleCreateMutation,
  stationPeopleListOptions,
  stationSamplesCreateMutation,
  stationSamplesListOptions,
  stationsGetOptions,
  storesListOptions
} from './generated/@tanstack/svelte-query.gen';

type AcquisitionQuery = NonNullable<AcquisitionsListData['query']>;

export const resources = ['people', 'samples', 'procedures', 'stores', 'folder_layouts', 'metadata_types'] as const;
export type Resource = (typeof resources)[number];

declare module '@tanstack/svelte-query' {
  interface Register {
    queryMeta: { resources?: Resource[]; failureTitle?: string };
    mutationMeta: { changes?: Resource; failureTitle?: string };
  }
}

function resource(resource: Resource | Resource[], failureTitle?: string) {
  return { meta: { resources: Array.isArray(resource) ? resource : [resource], failureTitle } };
}

// A refusal doesn't advance the Hub feed. Check only while a visible picker is awaiting delivery or replication.
function registrationInterval({ state }: { state: { data?: Pick<StationSample, 'registration'>[] } }) {
  return state.data?.some((row) => row.registration === 'waiting' || row.registration === 'syncing') ? 5000 : false;
}

export const queries = {
  station(station_id: string, fetch: typeof globalThis.fetch) {
    return stationsGetOptions({ path: { station_id }, fetch });
  },

  instruments(station_id: string) {
    return { ...instrumentsListOptions({ path: { station_id } }), staleTime: 15_000 };
  },

  inspection(station_id: string, name: string) {
    return { ...instrumentsGetOptions({ path: { station_id, name } }), staleTime: 0, gcTime: 60_000 };
  },

  stores() {
    return { ...storesListOptions(), ...resource('stores', "Couldn't load storage destinations"), staleTime: 15_000 };
  },

  folderLayouts() {
    return {
      ...folderLayoutsListOptions(),
      ...resource('folder_layouts', "Couldn't load folder layouts"),
      staleTime: 15_000
    };
  },

  procedureTypes(station_id: string) {
    return {
      ...procedureTypesListOptions({ path: { station_id } }),
      ...resource('metadata_types', "Couldn't load procedure types"),
      staleTime: 15_000
    };
  },

  metadataSchema(path: MetadataSchemaRef) {
    // Editing a schema creates a new version. Save the same version the operator previewed.
    return { ...metadataSchemasGetOptions({ path }), staleTime: Infinity };
  },

  people() {
    return { ...peopleListOptions(), ...resource('people', "Couldn't load operators"), staleTime: 30_000 };
  },

  samples(query?: SamplesListData['query']) {
    return { ...samplesListOptions({ query }), ...resource('samples'), staleTime: 30_000 };
  },

  sampleDirectory(query: SamplesSearchData['query']) {
    return {
      ...samplesSearchOptions({ query }),
      ...resource(['samples', 'procedures', 'metadata_types']),
      staleTime: 30_000
    };
  },

  sample(row_id: string) {
    return {
      ...samplesGetOptions({ path: { row_id } }),
      ...resource(['samples', 'metadata_types']),
      staleTime: 30_000
    };
  },

  procedures(sample: string) {
    return { ...proceduresListOptions({ query: { sample } }), ...resource('procedures'), staleTime: 30_000 };
  },

  metadataTypes(applies_to: 'sample' | 'procedure') {
    return {
      ...metadataSchemasListOptions({ query: { applies_to } }),
      ...resource('metadata_types'),
      staleTime: 30_000
    };
  },

  sampleNames(ids: string[]) {
    const id = [...new Set(ids)].sort();
    return {
      ...samplesNamesOptions({ query: { id } }),
      ...resource('samples'),
      enabled: id.length > 0,
      staleTime: 30_000
    };
  },

  stationPeople(station_id: string) {
    return {
      ...stationPeopleListOptions({ path: { station_id } }),
      ...resource('people', "Couldn't load operators"),
      refetchInterval: registrationInterval
    };
  },

  stationSamples(station_id: string) {
    return {
      ...stationSamplesListOptions({ path: { station_id } }),
      ...resource('samples', "Couldn't load samples"),
      staleTime: 5000,
      refetchInterval: registrationInterval
    };
  },

  acquisition(acquisition_id: string) {
    const path = { acquisition_id };
    return queryOptions({
      queryKey: acquisitionsGetQueryKey({ path }),
      queryFn: ({ signal }) => api.acquisitions.get({ path, signal }),
      staleTime: ({ state }) => (state.data?.acquisition.result ? Infinity : 0),
      gcTime: 60_000
    });
  },

  acquisitionLog(acquisition_id: string, source: string | undefined, ended: boolean) {
    const path = { acquisition_id };
    // Show more and Refresh both continue after the last sequence. Empty reads add no pages.
    return queryOptions<LogPage & { ended: boolean }>({
      queryKey: [...acquisitionsLogQueryKey({ path }), 'history', source],
      gcTime: 60_000,
      refetchOnMount: ({ state }) => state.data?.next_after_seq === null && !state.data.ended,
      queryFn: async ({ client, queryKey, signal }) => {
        const previous = client.getQueryData<LogPage>(queryKey);
        const after = previous?.next_after_seq ?? previous?.items.at(-1)?.seq ?? 0;
        const page = await acquisitionLogPage(acquisition_id, after, signal);
        return { ...page, ended, items: previous ? [...previous.items, ...page.items] : page.items };
      }
    });
  },

  acquisitions(query: AcquisitionQuery) {
    return { ...acquisitionsListOptions({ query }), staleTime: Infinity };
  }
};

export function acquisitionLogPage(acquisition_id: string, after_seq: number, signal?: AbortSignal) {
  return api.acquisitions.log({ path: { acquisition_id }, query: { after_seq }, signal });
}

// Acknowledge a registration only after the server saves it. A feed refresh can win the race.
function registered<T extends { id: string }>(
  { queryKey }: QueryKeyWithDataTag<QueryKey, T[], unknown>,
  added: NoInfer<T> | undefined
) {
  if (added) {
    queryClient.setQueryData(queryKey, (rows = []) =>
      rows.some((row) => row.id === added.id) ? rows : [...rows, added]
    );
  }
  // Even a lost response can mean the server accepted the registration.
  void queryClient.invalidateQueries({ queryKey });
}

export function invalidateResources(changed: Resource[]) {
  void queryClient.invalidateQueries({
    predicate: ({ meta }) => meta?.resources?.some((resource) => changed.includes(resource)) ?? false
  });
}

export const mutations = {
  createSample: mutationOptions({ ...samplesCreateMutation(), meta: { changes: 'samples' } }),
  editSample: mutationOptions({ ...samplesUpdateMutation(), meta: { changes: 'samples' } }),
  archiveSample: mutationOptions({ ...samplesArchiveMutation(), meta: { changes: 'samples' } }),
  linkParent: mutationOptions({ ...samplesAddParentMutation(), meta: { changes: 'samples' } }),
  recordProcedure: mutationOptions({ ...proceduresCreateMutation(), meta: { changes: 'procedures' } }),
  person: mutationOptions({
    ...peopleCreateMutation(),
    meta: { failureTitle: "Couldn't register operator" },
    onSettled(person) {
      registered(queries.people(), person);
    }
  }),
  stationPerson: mutationOptions({
    ...stationPeopleCreateMutation(),
    meta: { failureTitle: "Couldn't register operator" },
    onSettled(person, _error, { path }) {
      registered(queries.stationPeople(path.station_id), person);
    }
  }),
  stationSample: mutationOptions({
    ...stationSamplesCreateMutation(),
    meta: { failureTitle: "Couldn't register sample" },
    onSettled(sample, _error, { path }) {
      registered(queries.stationSamples(path.station_id), sample);
    }
  })
};
