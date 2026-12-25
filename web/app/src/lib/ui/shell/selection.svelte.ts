import { createQuery } from '@tanstack/svelte-query';
import { createContext } from 'svelte';

import { goto } from '$app/navigation';
import { page } from '$app/state';
import { ApiError } from '$lib/api/client';
import { queries } from '$lib/api/queries';
import { inspectedInstrument } from '$lib/models/instrument/factory';
import { SpimInstrument } from '$lib/models/instrument/spim.svelte';
import type { Station } from '$lib/models/station.svelte';
import { reportFailure } from '@voxel/kit/failures';

import { StationNavigation } from './navigation.svelte';

/**
 * The instrument the window shows, selected by URL. Selecting only changes what pages show; the station's open
 * instrument changes only through `askToOpen` and `askToClose`, and neither starts during an acquisition.
 */
export class InstrumentSelection {
  readonly #station: Station;
  readonly #params: () => { stationId: string; instrument?: string };
  readonly inspectionOptions;
  readonly missing;
  readonly problems;
  readonly session;
  readonly inspection;
  readonly instrument;
  readonly navigation: StationNavigation;
  #last = $state<string | null>(null);

  #sessionToClose: string | null = null;
  asking = $state(false);
  /** Instrument to open after the close, while the switch dialog shows. */
  pending = $state<string | null>(null);
  closing = $state(false);
  /** The instrument that was open when the switch was asked. */
  leaving = $state<string | null>(null);
  failure = $state<string | null>(null);

  constructor(station: Station, params: () => { stationId: string; instrument?: string }) {
    this.#station = station;
    this.navigation = new StationNavigation(station);
    this.#params = params;
    const name = $derived(params().instrument);
    this.session = $derived(station.session?.instrument.name === name ? station.session : null);
    $effect(() => {
      if (name) this.#last = name;
    });

    // Closed instruments use a saved snapshot. Config also observes it while a session is open.
    this.inspectionOptions = $derived({
      ...queries.inspection(station.id, name ?? ''),
      enabled: !!name && !page.error && station.feed.state === 'connected' && !!station.info
    });
    this.inspection = createQuery(() => ({
      ...this.inspectionOptions,
      enabled: this.inspectionOptions.enabled && !this.session
    }));
    const error = $derived(this.inspection.error);
    this.missing = $derived(error instanceof ApiError && error.status === 404);
    const snapshot = $derived(this.missing ? undefined : this.inspection.data);
    this.problems = $derived(snapshot?.problems ?? []);
    this.instrument = $derived(
      this.session?.instrument ?? (name && snapshot ? inspectedInstrument(name, snapshot) : null)
    );
  }

  /** The URL's instrument, else the last one shown, else the open one. */
  get selected(): string | null {
    return this.#params().instrument ?? this.#last ?? this.#station.session?.instrument.name ?? null;
  }

  href(name: string, place: string): string {
    return `/stations/${this.#params().stationId}/instruments/${encodeURIComponent(name)}/${place}`;
  }

  resumeHref(name: string, place: string): string {
    const open = this.#station.session?.instrument;
    const instrument = open?.name === name ? open : this.instrument?.name === name ? this.instrument : null;
    return this.href(name, this.navigation.destination(name, place, instrument));
  }

  /**
   * The page where the item at `loc` in the open instrument's data is set, named for people: a device, a profile or
   * its timing, a task in Run, or a file in Config. Null for a place no page shows.
   */
  placeOf(loc: (string | number)[]): { label: string; href: string } | null {
    const instrument = this.#station.session?.instrument;
    if (!instrument) return null;
    const [area, id, field] = loc.map(String);
    const go = (label: string, place: string) => ({ label, href: this.href(instrument.name, place) });
    const profile = (one: string): string => instrument.state.profile(one)?.label || one;
    if (area === 'devices' && id) return go(id, `devices/${encodeURIComponent(id)}`);
    if (area === 'profiles' && id && field === 'timelines') {
      return go(`${profile(id)}, Timing`, `timing/${encodeURIComponent(id)}`);
    }
    if (area === 'profiles' && id) return go(profile(id), `profiles/${encodeURIComponent(id)}`);
    if (area === 'plan') {
      const index = loc[1];
      if (instrument instanceof SpimInstrument && typeof index === 'number') {
        const task = instrument.state.get('plan')?.[index];
        if (task) return go(task.id, `run/${encodeURIComponent(task.id)}`);
      }
      return go('Run', 'run');
    }
    if (area === 'rig') return go('Rig config', 'config');
    if (area === 'default') return go('Default state', 'config/default');
    if (area === 'state') return go('Saved state', 'config/state');
    return null;
  }

  problemsHref(name: string): string {
    const files = new Set(this.problems.map((problem) => problem.loc[0]));
    const first = (['rig', 'default', 'state'] as const).find((file) => files.has(file)) ?? 'rig';
    return this.href(name, first === 'rig' ? 'config' : `config/${first}`);
  }

  get place(): string {
    return page.route.id?.split('/[instrument]/')[1]?.split('/')[0] || 'run';
  }

  get canCompare(): boolean {
    return !!this.instrument?.state.fields.length && !!this.instrument.defaultState.fields.length;
  }

  select(name: string): void {
    void goto(this.resumeHref(name, this.place), { keepFocus: true, noScroll: true });
  }

  get running(): boolean {
    return this.#station.session?.activity('acquisition') !== undefined;
  }

  askToOpen(name: string): void {
    if (this.running) return;
    if (this.#station.session) {
      this.failure = null;
      this.#sessionToClose = this.#station.session.id;
      this.leaving = this.#station.session.instrument.name;
      this.pending = name;
      return;
    }
    reportFailure(this.#station.launch(name));
  }

  askToClose(): void {
    if (this.running || !this.#station.session) return;
    this.#sessionToClose = this.#station.session.id;
    this.asking = true;
  }

  cancel(): void {
    this.#sessionToClose = null;
    this.asking = false;
    this.pending = null;
    this.failure = null;
  }

  async close(): Promise<void> {
    if (this.closing || !this.#sessionToClose) return;
    this.closing = true;
    try {
      await this.#station.close(this.#sessionToClose);
      this.cancel();
    } catch (error) {
      reportFailure(error);
    } finally {
      this.closing = false;
    }
  }

  async switch(): Promise<void> {
    const next = this.pending;
    if (this.closing || next === null) return;
    this.closing = true;
    this.failure = null;
    try {
      if (this.#sessionToClose) {
        await this.#station.close(this.#sessionToClose);
        this.#sessionToClose = null;
      }
      await this.#station.launch(next);
      this.cancel();
    } catch (error) {
      this.failure = error instanceof Error ? error.message : String(error);
    } finally {
      this.closing = false;
    }
  }
}

export const [useInstrumentSelection, provideInstrumentSelection] = createContext<InstrumentSelection>();
