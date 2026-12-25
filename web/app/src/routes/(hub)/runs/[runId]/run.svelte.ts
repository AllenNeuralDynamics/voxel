import { createQuery } from '@tanstack/svelte-query';
import { createContext } from 'svelte';

import { goto } from '$app/navigation';
import { page } from '$app/state';
import { queries } from '$lib/api/queries';
import { isLive } from '$lib/models/acquisition';
import { Acquisition } from '$lib/models/acquisition.svelte';
import { describeStorage } from '$lib/ui/acquisition';
import { useHub } from '$lib/ui/shell/context';
import { layoutPrefs } from '@voxel/kit/pane';

import { RUNS, runDestination, runPath, runSection, type RunDestination } from '../navigation';
import { refreshOnChange, useRuns } from '../runs.svelte';
import { filterVolumes, selectionOf, unfiltered, type Choice, type VolumeFilter } from './volumes';

export const [useRun, provideRun] = createContext<RunPage>();

// The parent layout keys this context by acquisition ID. Data and the record pages share it.
export class RunPage {
  readonly stationId;
  readonly id: string;
  readonly source;
  readonly detail;
  readonly data;
  constructor(id: string) {
    this.id = id;
    this.detail = createQuery(() => ({
      ...queries.acquisition(id),
      enabled: this.#hub.recordsReady
    }));
    // Changes to fetch status alone must not rebuild the model and its lazy views.
    const detail = $derived(this.detail.data);
    this.data = $derived(detail && new Acquisition(detail));

    // A direct link may have no list row. Follow the owning Station once it is known.
    this.stationId = $derived(detail?.station_id ?? this.#list.summary?.station_id ?? '');
    const cursor = $derived(this.stationId ? this.#hub.records(this.stationId) : undefined);
    this.source = $derived(cursor?.source);
    refreshOnChange(
      this.detail,
      () => (this.detail.isEnabled && !detail?.acquisition.result ? id : undefined),
      () => (cursor ? `${cursor.source}/${cursor.acquisitions}` : this.#hub.acquisitionListRevision(undefined, false))
    );
    $effect(() => {
      if (!this.data || !isLive(this.data.progress)) return;
      this.now = new Date();
      const timer = setInterval(() => (this.now = new Date()), 15_000);
      return () => clearInterval(timer);
    });
  }

  readonly destination = $derived(runDestination(page.route.id, page.params.profileId));
  readonly section = $derived(runSection(this.destination));
  readonly #list = useRuns();
  href(destination: RunDestination, hash = '') {
    return runPath(this.id, this.#list.queryString, destination) + hash;
  }
  visit(destination: RunDestination, replace = false) {
    return goto(this.href(destination), { replaceState: replace, noScroll: true });
  }

  now = $state(new Date());

  // The layout mounts record pages only once the acquisition is loaded.
  get acquisition(): Acquisition {
    if (!this.data) throw new Error('The acquisition has not loaded.');
    return this.data;
  }

  readonly #hub = useHub();
  readonly station = $derived(this.#hub.stations.find((s) => s.id === this.stationId));
  readonly stationName = $derived.by(() => this.station?.name ?? this.stationId);
  readonly instrumentName = $derived(
    this.station?.instruments.find((i) => i.id === this.acquisition.record.instrument_config.id)?.name ??
      this.acquisition.instrumentName ??
      this.acquisition.instrument.name
  );
  readonly rawData = $derived(describeStorage(this.acquisition.storage));
  readonly selection = new VolumeSelection((filter) =>
    filterVolumes(this.acquisition.tasks, this.acquisition.volumes, filter)
  );

  profileLabel(id: string) {
    return this.acquisition.profiles.get(id)?.profile.label || id;
  }
}

/** The map, sequence and inspector share one selection for this run. */
class VolumeSelection {
  readonly results;
  constructor(results: (filter: VolumeFilter) => ReturnType<typeof filterVolumes>) {
    this.results = $derived(results(this.#filter));
  }

  #choice = $state.raw<Choice>();
  #filter = $state.raw<VolumeFilter>(unfiltered);
  readonly current = $derived.by(() => selectionOf(this.results.groups, this.#choice));
  readonly filtered = $derived(this.#filter.tasks.length > 0 || this.#filter.statuses.length > 0);
  previewId = $state<string>();
  preferredStorage = $state<number>();
  #list = layoutPrefs.pref(RUNS.preferenceKey + '-volume-list', false);
  readonly browsing = $derived(this.#list.get() || !this.current.group);

  pick(choice: Choice) {
    this.#choice = choice;
  }
  selectVolume(index: number) {
    this.pick({ kind: 'volume', index });
  }
  filterBy(filter: VolumeFilter) {
    this.previewId = undefined;
    const previous = this.#choice;
    this.#filter = filter;
    if (previous?.kind === 'task') {
      if (this.current.group?.task !== previous.task) this.#choice = undefined;
    } else if (previous && this.current.volume?.index !== previous.index) this.#choice = undefined;
  }
  browse() {
    this.#list.set(true);
  }
  inspect(choice: Choice) {
    if (choice.kind === 'volume' && !this.results.matching.has(choice.index)) this.#filter = unfiltered;
    this.pick(choice);
    this.#list.set(false);
  }
}
