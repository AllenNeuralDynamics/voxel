import { api, queryClient } from '$lib/api/client';
import { Feed } from '$lib/api/feed/feed.svelte';
import { hubFeedUrl } from '$lib/api/feed/socket';
import type { AcquisitionSummary, ListedStation } from '$lib/api/generated';
import { invalidateResources, resources, type Resource } from '$lib/api/queries';

type HubRecords = Record<Resource | 'source', string>;
type StationRecords = { source: string; acquisitions: number; acquisition_list?: number; instruments: number };
type AcquisitionProgress = Pick<AcquisitionSummary, 'id' | 'revision' | 'completed'>;

/** One Hub feed and query cache per window, shared by the Hub, Station and detached Live routes. */
export class Hub {
  readonly api = api;
  readonly feed = new Feed(api, hubFeedUrl());
  readonly #records = $derived(this.feed.topics.get<HubRecords>('hub.records'));
  #fallback = $state(false);
  readonly recordsReady = $derived(this.#records !== undefined || this.#fallback);

  constructor() {
    $effect(() => {
      this.feed.open();
      return () => this.feed.close();
    });

    // Allow HTTP-only browsing if the initial feed snapshot is slow or unavailable.
    $effect(() => {
      if (this.recordsReady) return;
      const timer = setTimeout(() => (this.#fallback = true), 200);
      return () => clearTimeout(timer);
    });

    const pending = new Map<Resource, ReturnType<typeof setTimeout>>();
    function refresh(changed: Resource[]) {
      for (const resource of changed) {
        clearTimeout(pending.get(resource));
        pending.delete(resource);
      }
      invalidateResources(changed);
    }

    // The Hub publishes changes once per second. Let a single snapshot cover related writes.
    let previous: HubRecords | undefined;
    $effect(() => {
      const next = this.#records;
      if (!next) return;
      const before = previous;
      previous = next;
      if (!before && !this.#fallback) return;
      const changed = resources.filter((key) => before?.source !== next.source || before[key] !== next[key]);
      if (changed.length) refresh(changed);
    });

    $effect(() => {
      const unsubscribe = queryClient.getMutationCache().subscribe((event) => {
        if (event.type !== 'updated' || event.action.type !== 'success') return;
        const resource = event.mutation.meta?.changes;
        if (!resource) return;
        // A write can succeed over HTTP with a disconnected or stalled feed.
        if (this.feed.state !== 'connected' || !this.#records) refresh([resource]);
        else if (!pending.has(resource))
          pending.set(
            resource,
            setTimeout(() => refresh([resource]), 1500)
          );
      });
      return () => {
        unsubscribe();
        for (const timer of pending.values()) clearTimeout(timer);
        pending.clear();
      };
    });
  }

  readonly stations = $derived.by(() =>
    this.feed.topics.names('stations').flatMap((id) => this.feed.topics.get<ListedStation>(`stations.${id}`) ?? [])
  );

  records(id: string) {
    return this.feed.topics.get<StationRecords>(`stations.${id}.records`);
  }

  acquisitionProgress(id: string) {
    return this.feed.topics.get<AcquisitionProgress>(`stations.${id}.acquisition_progress`);
  }

  /** Completed counts affect the order only when sorting by volume count. */
  acquisitionListRevision(stations: readonly string[] | undefined, byVolumes: boolean) {
    return this.stations
      .filter(({ id }) => !stations?.length || stations.includes(id))
      .map(({ id }) => {
        const cursor = this.records(id);
        const list = cursor?.acquisition_list ?? cursor?.acquisitions;
        const completed = byVolumes ? this.acquisitionProgress(id)?.completed : undefined;
        return `${id}/${cursor?.source}/${list}/${completed}`;
      })
      .sort()
      .join(',');
  }
}
