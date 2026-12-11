import { Operator } from '$lib/core/operator.svelte';

// The dialog opens by itself when the page loads with no name
let open = $state(Operator.name === '');
let draft = $state(Operator.name);

/** The name dialog, which the rail avatar and the Run card's Operator row both open. The shell draws it. */
export class OperatorName {
  static get open(): boolean {
    return open;
  }

  static set open(value: boolean) {
    open = value;
  }

  /** The name in the dialog's field, not yet saved. */
  static get draft(): string {
    return draft;
  }

  static set draft(value: string) {
    draft = value;
  }

  /** Open the dialog with the name that is set. */
  static show(): void {
    draft = Operator.name;
    open = true;
  }
}
