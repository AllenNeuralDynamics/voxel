import { PrefGroup } from '@voxel/kit/pref';

const kept = new PrefGroup('operator');
const name = kept.pref<string>('name', '');
const since = kept.pref<number>('since', 0);

/**
 * Who uses the station in this browser. Each call carries the name, and the station records it with the runs and
 * changes. It is kept in this browser apart from the preferences, so resetting them keeps the name.
 */
export const Operator = {
  /** The name, or '' when nobody gave one. */
  get name(): string {
    return name.get().trim();
  },

  /** When the name was given, in ms since 1970, or 0 with no name. */
  get since(): number {
    return since.get();
  },

  /** Give a name, or '' to remove it. A new name restarts `since`; the same name keeps it. */
  set(next: string): void {
    const value = next.trim();
    if (value === Operator.name) return;
    name.set(value);
    since.set(value ? Date.now() : 0);
  }
};
