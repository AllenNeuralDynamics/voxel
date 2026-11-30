import { SvelteMap } from 'svelte/reactivity';

export interface Failure {
  key: string;
  title: string;
  detail?: string;
  last: number;
  count: number;
}

const KEPT = 100;

/** The actions that failed. A key that fails again adds to the count of its entry and moves it to the top. */
export class FailureList {
  /** In the order of `last`, oldest first. */
  readonly #entries = new SvelteMap<string, Failure>();

  /** Newest first. */
  get entries(): Failure[] {
    return [...this.#entries.values()].reverse();
  }

  get size(): number {
    return this.#entries.size;
  }

  add(key: string, title: string, detail?: string): Failure {
    const count = (this.#entries.get(key)?.count ?? 0) + 1;
    const failure = { key, title, detail, last: Date.now(), count };
    this.#entries.delete(key);
    this.#entries.set(key, failure);
    if (this.#entries.size > KEPT) this.#entries.delete(this.#entries.keys().next().value!);
    return failure;
  }

  remove(key: string): void {
    this.#entries.delete(key);
  }

  clear(): void {
    this.#entries.clear();
  }
}
