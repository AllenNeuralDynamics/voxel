import { untrack } from 'svelte';

import type { SpimSession, StorageSpace, StorageSpec } from '$lib/core/spim.svelte';
import type { Station } from '$lib/core/station.svelte';
import type { AcquisitionFolders } from '$lib/core/types';
import { Prefs } from '$lib/ui/prefs';

interface Answer<T> {
  session: SpimSession;
  value: T;
}

/**
 * Preview the open session's acquisition folders and disk usage. Folders keep `{start time}` until acquisition starts.
 * Each preview refreshes immediately on its first request and debounces changes once it has an answer.
 * Only the newest request started for each preview can supply a result, and only its session can display it.
 */
export class NextRun {
  static readonly #DELAY_MS = 250;

  readonly #station: Station;
  readonly #session: () => SpimSession | undefined;
  readonly #stop: () => void;
  #folders = $state.raw<Answer<AcquisitionFolders> | null>(null);
  #spaces = $state.raw<Answer<StorageSpace[]> | null>(null);

  constructor(station: Station, session: () => SpimSession | undefined) {
    this.#station = station;
    this.#session = session;
    this.#stop = $effect.root(() => {
      this.#follow(
        (current) => {
          void current.instrument.state.get('plan');
          const name = this.name.trim() || null;
          return () => current.acquisitionFolders(name);
        },
        () => this.#own(this.#folders),
        (answer) => (this.#folders = answer)
      );
      this.#follow(
        (current) => {
          const state = current.instrument.state;
          void [state.get('plan'), state.get('profiles'), state.get('writer')];
          const storage = this.storage;
          return () => current.acquisitionSpace(storage);
        },
        () => this.#own(this.#spaces),
        (answer) => (this.#spaces = answer)
      );
    });
  }

  /** Kept in this browser for the open instrument until a run starts; an empty name is not kept. */
  get name(): string {
    const instrument = this.#session()?.instrument.name;
    return instrument ? (Prefs.nameDrafts.get()[instrument] ?? '') : '';
  }

  set name(value: string) {
    const instrument = this.#session()?.instrument.name;
    if (!instrument) return;
    const drafts = Object.fromEntries(Object.entries(Prefs.nameDrafts.get()).filter(([key]) => key !== instrument));
    Prefs.nameDrafts.set(value ? { ...drafts, [instrument]: value } : drafts);
  }

  /**
   * This browser's unstarted pick, else where the last run wrote, else local. A pick that names a store or root the
   * station no longer has is passed over.
   */
  get storage(): StorageSpec {
    const session = this.#session();
    const stores = session?.remoteStores ?? {};
    const usable = (spec: StorageSpec | undefined): StorageSpec | undefined =>
      spec && (!spec.remote || Object.values(stores[spec.remote.store]?.roots ?? {}).includes(spec.remote.root))
        ? spec
        : undefined;
    const pick = session ? Prefs.destinationDrafts.get()[session.instrument.name] : undefined;
    return usable(pick) ?? usable(this.#station.lastRun?.storage) ?? { remote: null };
  }

  set storage(spec: StorageSpec) {
    const instrument = this.#session()?.instrument.name;
    if (instrument) Prefs.destinationDrafts.set({ ...Prefs.destinationDrafts.get(), [instrument]: spec });
  }

  get folders(): AcquisitionFolders | undefined {
    return this.#own(this.#folders);
  }

  get spaces(): StorageSpace[] | undefined {
    return this.#own(this.#spaces);
  }

  dispose(): void {
    this.#stop();
  }

  #own<T>(answer: Answer<T> | null): T | undefined {
    return answer && answer.session === this.#session() ? answer.value : undefined;
  }

  #follow<T>(
    inputs: (session: SpimSession) => () => Promise<T>,
    answered: () => T | undefined,
    keep: (answer: Answer<T> | null) => void
  ): void {
    let newest = 0;
    $effect(() => {
      const current = this.#session();
      if (!current) return;
      const ask = inputs(current);
      const delay = untrack(answered) === undefined ? 0 : NextRun.#DELAY_MS;
      const timer = setTimeout(() => {
        const asked = ++newest;
        ask().then(
          (value) => {
            if (asked === newest) keep({ session: current, value });
          },
          () => {
            if (asked === newest) keep(null);
          }
        );
      }, delay);
      return () => clearTimeout(timer);
    });
  }
}
