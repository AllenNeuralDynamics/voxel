import type { EnumeratedModel } from '../models.svelte';
import { useValue } from '../value.svelte';

/** Use null or undefined for an unknown value. Supply options with distinct, nonempty string representations. */
export type EnumeratedProps<T extends string | number> =
  | { value: T | null | undefined; options: readonly T[]; onChange: (value: T) => unknown; model?: never }
  | { model: EnumeratedModel<T>; value?: never; options?: never; onChange?: never };

interface Source<T extends string | number> {
  value?: T | null;
  options?: readonly T[];
  onChange?: (value: T) => unknown;
  model?: EnumeratedModel<T>;
  disabled?: boolean;
}

/** Bits UI uses the empty string for no selection. */
export function optionKey(option: string | number | null | undefined): string {
  return option == null ? '' : String(option);
}

export function useEnumerated<T extends string | number>(props: () => Source<T>) {
  const control = useValue<T, T | null | undefined>(props);
  const options = $derived.by(() => {
    const { model, options = [] } = props();
    return model ? model.options : options;
  });

  return {
    get value(): T | null {
      return control.value ?? null;
    },
    get options(): readonly T[] {
      return options;
    },
    get disabled(): boolean {
      return control.disabled;
    },
    get pending(): boolean {
      return control.pending;
    },
    pick(key: string): void {
      const next = options.find((option) => optionKey(option) === key);
      if (next !== undefined && next !== control.value) void control.change(next);
    }
  };
}
