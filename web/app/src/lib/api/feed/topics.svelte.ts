import { SvelteMap } from 'svelte/reactivity';

import type { FeedMessage } from './feed.svelte';

type Cursor = FeedMessage<unknown>['cursor'];
type Progress = { cursor?: Cursor; listeners: Set<(cursor: Cursor) => void> };

/**
 * Reactive feed values. Reading a topic tracks that key. The server splits a value into 1 topic per field, key or
 * index, so `a.b` may be a topic or a path inside the topic `a`: reads give the same either way.
 */
export class Topics {
  readonly #cells: SvelteMap<string, unknown>;
  readonly #prefix: string;

  readonly #progress: Progress;

  constructor(cells = new SvelteMap<string, unknown>(), prefix = '', progress: Progress = { listeners: new Set() }) {
    this.#progress = progress;
    this.#cells = cells;
    this.#prefix = prefix;
  }

  /** Start an independent topic map from these entries. */
  static of(values: Record<string, unknown>): Topics {
    return new Topics(new SvelteMap(Object.entries(values)));
  }

  /** The topic `name`, else the value at the rest of the path inside the nearest topic above it. `''` is the scope. */
  get<T>(name: string): T | undefined {
    let key = (this.#prefix + name).replace(/\.$/, '');
    const rest: string[] = [];
    while (!this.#cells.has(key)) {
      const cut = key.lastIndexOf('.');
      if (cut < 0) return undefined;
      rest.unshift(key.slice(cut + 1));
      key = key.slice(0, cut);
    }
    const at = (value: unknown, part: string) => (value as Record<string, unknown> | null | undefined)?.[part];
    return rest.reduce(at, this.#cells.get(key)) as T | undefined;
  }

  /** The value at `prefix` as 1 object, however deep it is split: its own topic, else built from its child topics. */
  whole<T>(prefix: string): T | undefined {
    const value = this.get<T>(prefix);
    if (value !== undefined) return value;
    // Scan the topic names once. Recursively calling names() for every visit and
    // camera makes reading a large acquisition quadratic on every progress update.
    const start = prefix ? this.#prefix + prefix + '.' : this.#prefix;
    const root: Record<string, unknown> = Object.create(null);
    let found = false;
    for (const key of this.#cells.keys()) {
      if (!key.startsWith(start)) continue;
      found = true;
      const parts = key.slice(start.length).split('.');
      let parent = root;
      for (let i = 0; i < parts.length - 1; i++) {
        parent = (parent[parts[i]] ??= Object.create(null)) as Record<string, unknown>;
      }
      parent[parts.at(-1)!] = this.#cells.get(key);
    }
    return found ? (root as T) : undefined;
  }

  has(name: string): boolean {
    return this.#cells.has(this.#prefix + name);
  }

  /**
   * The next name part under `prefix`, in arrival order. Changes only when a topic is added or removed. With no topic
   * under it, the keys of the value at `prefix`.
   */
  names(prefix = ''): string[] {
    const start = prefix ? `${this.#prefix}${prefix}.` : this.#prefix;
    const found = new Set<string>();
    for (const key of this.#cells.keys()) {
      if (key.startsWith(start)) found.add(key.slice(start.length).split('.', 1)[0]);
    }
    if (found.size > 0) return [...found];
    const value = this.get(prefix);
    return value && typeof value === 'object' ? Object.keys(value) : [];
  }

  /** Read a subtree of the same live map using names relative to the prefix. */
  scope(prefix: string): Topics {
    return new Topics(this.#cells, `${this.#prefix}${prefix}.`, this.#progress);
  }

  /** Frame readers need the state cursor that goes with the applied topics, including after a reconnect. */
  onApplied(listener: (cursor: Cursor) => void) {
    const { cursor, listeners } = this.#progress;
    if (cursor) listener(cursor);
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }

  /** Forget every topic, as when the feed closes. */
  clear(): void {
    this.#progress.cursor = undefined;
    this.#cells.clear();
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
    this.#progress.cursor = message.cursor;
    for (const listener of this.#progress.listeners) listener(message.cursor);
  }
}
