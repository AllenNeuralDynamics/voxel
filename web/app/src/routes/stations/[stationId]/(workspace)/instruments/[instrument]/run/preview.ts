import type { PlanEdit, PlanLayout } from '$lib/models/instrument/plan';

/** The handles track the pointer at display speed. Sample just the latest edit when the planner is free. */
export class PlanPreview {
  readonly #query: (edit: PlanEdit) => Promise<PlanLayout>;
  readonly #show: (layout?: PlanLayout) => void;
  #pending?: PlanEdit;
  #busy = false;
  #generation = 0;
  #next = 0;
  #timer?: ReturnType<typeof setTimeout>;
  #published?: () => void;

  constructor(query: (edit: PlanEdit) => Promise<PlanLayout>, show: (layout?: PlanLayout) => void) {
    this.#query = query;
    this.#show = show;
  }

  update(edit: PlanEdit) {
    if (this.#published) this.clear();
    this.#pending = edit;
    this.#send();
  }

  #send() {
    if (!this.#pending || this.#busy || this.#timer !== undefined) return;
    const wait = this.#next - performance.now();
    if (wait > 0) {
      this.#timer = setTimeout(() => {
        this.#timer = undefined;
        this.#send();
      }, Math.ceil(wait));
      return;
    }
    const generation = this.#generation;
    const edit = this.#pending;
    this.#pending = undefined;
    this.#busy = true;
    this.#next = performance.now() + 40;
    void this.#query(edit)
      // A failed preview falls back to the saved plan. Only a failed save reports an edit error.
      .catch(() => undefined)
      .then((layout) => {
        if (generation === this.#generation) this.#show(layout);
        this.#busy = false;
        this.#send();
      });
  }

  #stop() {
    this.#generation++;
    clearTimeout(this.#timer);
    this.#timer = undefined;
    this.#pending = undefined;
    this.#next = 0;
    this.#published?.();
    this.#published = undefined;
  }

  clear() {
    this.#stop();
    this.#show();
  }

  /** Keep the last preview and grip in place until the feed publishes the edit, even if HTTP finishes first. */
  async commit(save: Promise<void>) {
    this.#stop();
    const generation = this.#generation;
    const published = new Promise<void>((resolve) => {
      this.#published = resolve;
    });
    try {
      await save;
      if (generation !== this.#generation) return;
      // A no-op may never publish. Never hold the editor open for a missing feed update.
      this.#timer = setTimeout(() => this.clear(), 1000);
      await published;
    } finally {
      if (generation === this.#generation) this.clear();
    }
  }
}
