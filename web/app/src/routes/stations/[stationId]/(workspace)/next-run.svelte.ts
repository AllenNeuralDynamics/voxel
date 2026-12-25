import { createContext, getAbortSignal, untrack } from 'svelte';

import type { AcquisitionFolders } from '$lib/models/instrument/session.svelte';
import type { SpimSession } from '$lib/models/instrument/spim.svelte';
import type { StorageSpec } from '$lib/models/instrument/state';
import { Prefs } from '$lib/ui/prefs';

/**
 * The open session's acquisition folders, shown before Start. They keep `{start time}` until acquisition starts.
 * They are asked for at once on the first request, and changes are debounced once there is an answer.
 * Only the newest request can supply a result, and only its session can display it.
 */
export class NextRun {
  static readonly #DELAY_MS = 250;

  readonly #session: () => SpimSession | undefined;
  #preview = $state.raw<{ sessionId: string; folders: AcquisitionFolders }>();

  constructor(session: () => SpimSession | undefined) {
    this.#session = session;
    // Saving the current Station page also updates the picks group. Only a changed name affects the preview.
    const draft = $derived(this.name.trim() || null);
    $effect(() => {
      const current = session();
      if (!current) return;
      // The server resolves both templates against the current plan and its task metadata.
      void current.instrument.state.get('plan');
      void current.instrument.state.get('folder_layout');
      const name = draft;
      const delay = untrack(() => this.folders) ? NextRun.#DELAY_MS : 0;
      const signal = getAbortSignal();
      const timer = setTimeout(async () => {
        try {
          const folders = await current.acquisitionFolders(name);
          if (!signal.aborted) this.#preview = { sessionId: current.id, folders };
        } catch {
          if (!signal.aborted) this.#preview = undefined;
        }
      }, delay);
      return () => clearTimeout(timer);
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
    return this.#preview?.sessionId === this.#session()?.id ? this.#preview?.folders : undefined;
  }
}

export const [useNextRun, provideNextRun] = createContext<NextRun>();
