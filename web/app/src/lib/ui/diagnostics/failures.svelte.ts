import { CancelledError, type QueryClient } from '@tanstack/svelte-query';
import { createContext, onDestroy } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import { type Api, ApiError, type HttpMethod } from '$lib/api/client';
import { toast } from '@voxel/kit';
import { describeChain, errorMessage, type Issue, type ReportOptions } from '@voxel/kit/failures';

/** A failure that the app reported, such as a request that the station refused. */
export interface ReportedFailure {
  key: string;
  /** What the person tried to do, when the report says; else the error's text. */
  title: string;
  /** The error's text, under a title that the report gave. */
  detail?: string;
  /** The chain of the error behind each issue, 1 line for each issue that has one. */
  cause?: string;
  /** The issues of a request that the station refused, each with its code. Empty for any other error. */
  issues: Issue[];
  last: number;
  count: number;
}

/**
 * One list per window. Repeated failures move to the top and increment their count.
 * A successful request clears the matching entry and its toast.
 */
export class FailureList {
  static readonly #KEPT = 100;

  /** In the order of `last`, oldest first. */
  readonly #entries = new SvelteMap<string, ReportedFailure>();
  readonly #revealers = new Set<(key: string) => void>();

  constructor(api: Api, client: QueryClient) {
    onDestroy(api.onSuccess((method, path) => this.remove(FailureList.#requestKey(method, path))));
    // One error per fetch, regardless of how many components observe it.
    onDestroy(
      client.getQueryCache().subscribe((event) => {
        if (event.type !== 'updated' || event.action.type !== 'error') return;
        const title = event.query.meta?.failureTitle;
        if (!title || event.action.error instanceof CancelledError) return;
        this.report(event.action.error, { title, toast: event.query.state.data === undefined });
      })
    );
    onDestroy(
      client.getMutationCache().subscribe((event) => {
        if (event.type !== 'updated' || event.action.type !== 'error') return;
        const title = event.mutation.meta?.failureTitle;
        if (title) this.report(event.action.error, { title });
      })
    );
  }

  /** Newest first. */
  get entries(): ReportedFailure[] {
    return [...this.#entries.values()].reverse();
  }

  get size(): number {
    return this.#entries.size;
  }

  /**
   * Adds a reported failure, and shows it in a toast unless `toast` is false. An error toast has no timer: it goes
   * when it is closed, or when its entry goes. Its Diagnostics button shows the entry there, where a window has them.
   */
  report(error: unknown, options: ReportOptions = {}): void {
    const failure = this.#record(error, options);
    if (options.toast === false) return;
    toast.error(failure.title, {
      id: failure.key,
      description: [failure.detail, failure.cause].filter(Boolean).join('\n') || undefined,
      duration: Number.POSITIVE_INFINITY,
      action: this.canReveal ? { label: 'Diagnostics', onClick: () => this.reveal(failure.key) } : undefined
    });
  }

  /** Whether a window shows the entries, so an entry can be revealed. */
  get canReveal(): boolean {
    return this.#revealers.size > 0;
  }

  /** Shows the entry in the Diagnostics panel. */
  reveal(key: string): void {
    for (const listener of this.#revealers) listener(key);
  }

  /** Calls `listener` with the key of each entry to show. Returns a function that stops it. */
  onReveal(listener: (key: string) => void): () => void {
    this.#revealers.add(listener);
    return () => this.#revealers.delete(listener);
  }

  /** A failed request is keyed by its method and path, so a repeat counts. */
  #record(error: unknown, options: ReportOptions): ReportedFailure {
    const message = errorMessage(error);
    const title = options.title ?? message;
    const key = error instanceof ApiError ? FailureList.#requestKey(error.method, error.path) : title;
    const count = (this.#entries.get(key)?.count ?? 0) + 1;
    const detail = options.title === undefined ? undefined : message;
    const issues = error instanceof ApiError ? (error.problem?.errors ?? []) : [];
    const causes = issues.filter((issue) => issue.cause.length > 0).map((issue) => describeChain(issue.cause));
    const cause = causes.length > 0 ? causes.join('\n') : undefined;
    const failure = { key, title, detail, cause, issues, last: Date.now(), count };
    this.#entries.delete(key);
    this.#entries.set(key, failure);
    if (this.#entries.size > FailureList.#KEPT) this.remove(this.#entries.keys().next().value!);
    return failure;
  }

  remove(key: string): void {
    if (this.#entries.delete(key)) toast.dismiss(key);
  }

  clear(): void {
    for (const key of this.#entries.keys()) toast.dismiss(key);
    this.#entries.clear();
  }

  static #requestKey(method: HttpMethod, path: string): string {
    return `${method} ${path}`;
  }
}

export const [useFailures, provideFailures] = createContext<FailureList>();
