import { Operator } from '$lib/core/operator.svelte';

// The dialog opens by itself when the page loads with nobody picked
let open = $state(Operator.id === '');

/** The dialog that picks who uses the station, which the rail avatar and the Run card's Operator row both open. The
 * shell draws it. */
export class OperatorName {
  static get open(): boolean {
    return open;
  }

  static set open(value: boolean) {
    open = value;
  }

  /** Open the dialog. */
  static show(): void {
    open = true;
  }
}
