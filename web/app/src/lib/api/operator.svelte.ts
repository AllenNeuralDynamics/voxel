import { PrefGroup } from '@voxel/kit/pref';

import type { Operator as OperatorIdentity } from './generated';

const kept = new PrefGroup('operator');
const id = kept.pref<string>('id', '');
const name = kept.pref<string>('name', '');
const since = kept.pref<number>('since', 0);

/**
 * Who uses the station in this browser: a person of the station. Each call carries their id, and the station records
 * it with the runs and changes. It is kept in this browser apart from the preferences, so resetting them keeps it.
 */
export const Operator = {
  /** The person's id, or '' when nobody picked one. */
  get id(): string {
    return id.get();
  },

  /** The person's name as it was when they were picked, or ''. */
  get name(): string {
    return name.get().trim();
  },

  /** When the person was picked, in ms since 1970, or 0 with nobody. */
  get since(): number {
    return since.get();
  },

  /** Pick a person, or null for nobody. Another person restarts `since`; the same person keeps it. */
  set(next: OperatorIdentity | null): void {
    name.set(next?.name ?? '');
    if ((next?.id ?? '') === Operator.id) return;
    id.set(next?.id ?? '');
    since.set(next ? Date.now() : 0);
  }
};
