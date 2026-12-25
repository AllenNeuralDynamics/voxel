import type { ListedStation } from '$lib/api/generated';

// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
declare global {
  namespace App {
    interface Error {
      message: string;
      heading?: string;
      station?: Pick<ListedStation, 'id' | 'name'>;
    }
    // interface Locals {}
    // interface PageData {}
    interface PageState {
      /** Temporary expansion over the split browser, scoped to one acquisition. */
      expandedRun?: { key: string; fromSplit?: boolean };
    }
    // interface Platform {}
  }
}

export {};
