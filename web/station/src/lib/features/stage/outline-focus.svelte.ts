/**
 * The active point of the shown task's outline, by its index, shared by the map and the task page. `hovered` is the
 * point under the pointer in either; `picked` is the point last clicked in either.
 */
export class OutlineFocus {
  hovered = $state<number | null>(null);
  picked = $state<number | null>(null);
}
