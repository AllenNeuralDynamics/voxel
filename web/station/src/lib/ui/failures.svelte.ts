import { untrack } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import { ApiError, type HttpMethod } from '$lib/core/client.svelte';
import type { Station } from '$lib/core/station.svelte';
import { errorMessage, type ReportOptions } from '@voxel/kit/failures';

export interface Failure {
  key: string;
  title: string;
  detail?: string;
  last: number;
  count: number;
}

/**
 * The actions that failed, for the Diagnostics panel. A key that fails again adds to the count of its entry and moves
 * it to the top. A request that works later removes its entry, and a new or closed instrument session clears them
 * all. Create during component init.
 */
export class FailureList {
  static readonly #KEPT = 100;

  /** In the order of `last`, oldest first. */
  readonly #entries = new SvelteMap<string, Failure>();

  constructor(station: Station) {
    $effect(() => station.client.onSuccess((method, path) => this.remove(FailureList.#requestKey(method, path))));
    $effect(() => {
      void station.session?.id;
      untrack(() => this.clear());
    });
  }

  /** Newest first. */
  get entries(): Failure[] {
    return [...this.#entries.values()].reverse();
  }

  get size(): number {
    return this.#entries.size;
  }

  /** Adds a reported failure. A failed request is keyed by its method and path, so a repeat counts. */
  record(error: unknown, options: ReportOptions = {}): Failure {
    const message = errorMessage(error);
    const title = options.title ?? message;
    const key = error instanceof ApiError ? FailureList.#requestKey(error.method, error.path) : title;
    const count = (this.#entries.get(key)?.count ?? 0) + 1;
    const failure = { key, title, detail: options.title === undefined ? undefined : message, last: Date.now(), count };
    this.#entries.delete(key);
    this.#entries.set(key, failure);
    if (this.#entries.size > FailureList.#KEPT) this.#entries.delete(this.#entries.keys().next().value!);
    return failure;
  }

  remove(key: string): void {
    this.#entries.delete(key);
  }

  clear(): void {
    this.#entries.clear();
  }

  static #requestKey(method: HttpMethod, path: string): string {
    return `${method} ${path}`;
  }
}
