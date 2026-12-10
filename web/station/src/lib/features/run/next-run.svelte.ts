import { untrack } from 'svelte';

import type { SpimSession } from '$lib/core/spim.svelte';
import type { AcquisitionFolders, StorageSpec } from '$lib/core/types';
import { Prefs } from '$lib/ui/prefs';

interface Answer<T> {
  session: SpimSession;
  value: T;
}

/**
 * The open session's acquisition folders, shown before Start. They keep `{start time}` until acquisition starts.
 * They are asked for at once on the first request, and changes are debounced once there is an answer.
 * Only the newest request can supply a result, and only its session can display it.
 */
export class NextRun {
  static readonly #DELAY_MS = 250;

  readonly #session: () => SpimSession | undefined;
  readonly #stop: () => void;
  #folders = $state.raw<Answer<AcquisitionFolders> | null>(null);

  constructor(session: () => SpimSession | undefined) {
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

  /** Where the instrument writes the next run: its saved choice, the same in every browser. */
  get storage(): StorageSpec {
    return this.#session()?.instrument.state.get('storage') ?? { remote: null };
  }

  get folders(): AcquisitionFolders | undefined {
    return this.#own(this.#folders);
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
