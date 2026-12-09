/**
 * Compare JSON-like trees by enumerable key, including array indices. Missing values, undefined and null compare
 * equal at leaves. Use acyclic input.
 */
export class ObjectDiff {
  /** The items of a list or a map by key, or undefined for a plain value. */
  static parts(value: unknown): Record<string, unknown> | undefined {
    return value !== null && typeof value === 'object' ? (value as Record<string, unknown>) : undefined;
  }

  /** The keys of `now`, then the keys that only `was` has. Empty when neither is a list or a map. */
  static keys(now: unknown, was: unknown): string[] {
    return [...new Set([...Object.keys(ObjectDiff.parts(now) ?? {}), ...Object.keys(ObjectDiff.parts(was) ?? {})])];
  }

  /**
   * Count differing leaves. Comparing a container to a scalar counts at least once, even for an empty container.
   * Two containers are compared solely by their children.
   */
  static count(now: unknown, was: unknown): number {
    const [a, b] = [ObjectDiff.parts(now), ObjectDiff.parts(was)];
    if (!a && !b) return (now ?? null) === (was ?? null) ? 0 : 1;
    const inside = ObjectDiff.keys(now, was).reduce((sum, key) => sum + ObjectDiff.count(a?.[key], b?.[key]), 0);
    return a && b ? inside : Math.max(1, inside);
  }

  static same(now: unknown, was: unknown): boolean {
    return ObjectDiff.count(now, was) === 0;
  }
}
