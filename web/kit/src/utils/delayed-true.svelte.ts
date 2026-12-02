/**
 * Delay the rising edge of a reactive flag. A false condition cancels the timer and clears the flag.
 * Call during component initialization so effect cleanup cancels the timer on teardown.
 */
export function delayedTrue(condition: () => boolean, ms: number): { readonly current: boolean } {
  // Track only the boolean, so unrelated changes inside `condition` do not restart the timer.
  const active = $derived(condition());
  let current = $state(false);
  $effect(() => {
    if (!active) {
      current = false;
      return;
    }
    const timer = setTimeout(() => {
      current = true;
    }, ms);
    return () => clearTimeout(timer);
  });
  return {
    get current() {
      return current;
    }
  };
}
