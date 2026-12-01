import type { SpimSession } from '$lib/core/spim.svelte';
import { Prefs } from '$lib/ui/prefs';

/**
 * The folders that a run would write to if it started now, from the instrument: the run's own, and each task's
 * inside it. `name` is the run's name, typed on the run card; it is kept in this browser for the open instrument until
 * a run starts, and an empty name is not kept. They are asked for again a moment after the plan or the name changes;
 * the time in them is when they were asked for, as Start takes its own.
 */
export class RunFolders {
  static readonly #DELAY_MS = 250;

  #folders = $state.raw<Record<string, string>>({});
  readonly #session: () => SpimSession | undefined;
  readonly #stop: () => void;

  constructor(session: () => SpimSession | undefined) {
    this.#session = session;
    this.#stop = $effect.root(() => {
      $effect(() => {
        const current = session();
        void current?.instrument.state.get('plan');
        const name = this.name.trim() || null;
        if (!current) return;
        const timer = setTimeout(() => {
          current.acquisitionFolders(name).then(
            (folders) => (this.#folders = folders),
            () => (this.#folders = {})
          );
        }, RunFolders.#DELAY_MS);
        return () => clearTimeout(timer);
      });
    });
  }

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

  /** The run's own folder: the first level of every task's folder. */
  get run(): string | undefined {
    return Object.values(this.#folders)[0]?.split('/')[0];
  }

  task(id: string): string | undefined {
    return this.#folders[id];
  }

  dispose(): void {
    this.#stop();
  }
}
