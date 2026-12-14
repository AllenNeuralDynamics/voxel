import { SvelteMap } from 'svelte/reactivity';

import type { FeedMessage } from './client.svelte';

/** Reactive feed values. Reading a topic tracks that key. */
export class Topics {
  readonly #cells: SvelteMap<string, unknown>;
  readonly #prefix: string;

  constructor(cells = new SvelteMap<string, unknown>(), prefix = '') {
    this.#cells = cells;
    this.#prefix = prefix;
  }

  /** Start an independent topic map from these entries. */
  static of(values: Record<string, unknown>): Topics {
    return new Topics(new SvelteMap(Object.entries(values)));
  }

  get<T>(name: string): T | undefined {
    return this.#cells.get(this.#prefix + name) as T | undefined;
  }

  has(name: string): boolean {
    return this.#cells.has(this.#prefix + name);
  }

  /** The next name part under `prefix`, in arrival order. Changes only when a topic is added or removed. */
  names(prefix = ''): string[] {
    const start = prefix ? `${this.#prefix}${prefix}.` : this.#prefix;
    const found = new Set<string>();
    for (const key of this.#cells.keys()) {
      if (key.startsWith(start)) found.add(key.slice(start.length).split('.', 1)[0]);
    }
    return [...found];
  }

  /** Read a subtree of the same live map using names relative to the prefix. */
  scope(prefix: string): Topics {
    return new Topics(this.#cells, `${this.#prefix}${prefix}.`);
  }

  /** Message keys are absolute even on a scoped view. Null deletes a topic. A full message replaces the whole map. */
  apply(message: FeedMessage<unknown>): void {
    if (message.full) {
      for (const key of this.#cells.keys()) {
        if (!Object.hasOwn(message.topics, key)) this.#cells.delete(key);
      }
    }
    for (const [key, value] of Object.entries(message.topics)) {
      if (value === null) this.#cells.delete(key);
      else this.#cells.set(key, value);
    }
  }
}
