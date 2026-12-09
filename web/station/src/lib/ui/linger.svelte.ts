import { untrack } from 'svelte';

/**
 * A value that stays at least `ms` before it changes to another, and `ms` after its source turns null, so a brief
 * value does not flash. A value that a newer one replaces while it waits is never shown. Create during component init.
 */
export class Linger<T> {
  #current = $state<T | null>(null);
  #shownAt = 0;

  constructor(source: () => T | null, ms: number) {
    // Rerun only on a new value; an equal value must not restart the timer.
    const now = $derived(source());
    $effect(() => {
      const value = now;
      if (value === null) {
        const timer = setTimeout(() => (this.#current = null), ms);
        return () => clearTimeout(timer);
      }
      const shown = untrack(() => this.#current);
      if (shown === value) return;
      const wait = shown === null ? 0 : this.#shownAt + ms - performance.now();
      if (wait <= 0) {
        this.#show(value);
        return;
      }
      const timer = setTimeout(() => this.#show(value), wait);
      return () => clearTimeout(timer);
    });
  }

  get current(): T | null {
    return this.#current;
  }

  #show(value: T): void {
    this.#current = value;
    this.#shownAt = performance.now();
  }
}
