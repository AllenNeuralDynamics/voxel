<script lang="ts" module>
  import { tv } from 'tailwind-variants';

  const comboboxStyles = tv({
    slots: {
      input: 'min-w-0 flex-1 bg-transparent text-fg outline-none placeholder:text-fg-muted',
      trigger: 'flex shrink-0 items-center outline-none',
      list: [
        'z-50 w-(--bits-combobox-anchor-width) frame-floating p-1 text-fg',
        'origin-(--bits-combobox-content-transform-origin)',
        'data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95',
        'data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95'
      ],
      option:
        'flex cursor-default items-center gap-2 rounded-sm py-1 outline-none select-none data-highlighted:bg-element-hover',
      icon: 'shrink-0',
      check: 'flex shrink-0 items-center justify-center'
    },
    variants: {
      size: {
        sm: {
          input: 'pl-1.5',
          trigger: 'px-1.5',
          option: 'min-h-ui-sm px-1.5 text-base',
          icon: 'size-2.5',
          check: 'size-3'
        },
        md: {
          input: 'pl-1.5',
          trigger: 'px-1.5',
          option: 'min-h-ui-md px-1.5 text-base',
          icon: 'size-3',
          check: 'size-3'
        },
        lg: { input: 'pl-2', trigger: 'px-2', option: 'min-h-ui-lg px-2 text-lg', icon: 'size-3.5', check: 'size-3.5' }
      }
    }
  });
</script>

<script lang="ts" generics="T extends string | number">
  import { Combobox, type ComboboxInputProps } from 'bits-ui';

  import { Check, ChevronDown, Plus } from '../../icons';
  import { cn } from '../../utils/cn';
  import { box } from '../box';
  import { type EnumeratedProps, optionKey, useEnumerated } from './enumerated.svelte';

  type Attributes = Omit<
    ComboboxInputProps,
    'child' | 'children' | 'class' | 'disabled' | 'placeholder' | 'ref' | 'size' | 'style' | 'value' | `on${string}`
  >;

  /**
   * Picks 1 option by typing part of its text: the list keeps the options that match. A click on the box, Down Arrow
   * or the chevron shows every option. Use it for a long list that people search, such as names. With `onCreate`, a
   * text that matches no option exactly adds an "Add" item, so a person can give a new option.
   */
  type Props = EnumeratedProps<T> &
    Attributes & {
      /** The text of an option, which typing matches. By default, the option shows as it is. */
      formatLabel?: (option: T) => string;
      /** Called with the typed text when a person picks "Add". Without it, only the options can be picked. */
      onCreate?: (text: string) => unknown;
      placeholder?: string;
      disabled?: boolean;
      size?: 'sm' | 'md' | 'lg';
      /** `plain` has no line and no fill until you point at it. */
      variant?: 'filled' | 'plain';
      side?: 'top' | 'bottom';
      class?: string;
    };

  let {
    value,
    options,
    onChange,
    model,
    formatLabel = String,
    onCreate,
    placeholder = 'Type to search…',
    disabled = false,
    size = 'sm',
    variant = 'filled',
    side = 'bottom',
    class: className,
    ...attributes
  }: Props = $props();

  // A key that no option has: picking it calls onCreate
  const CREATE = '\u0000create';
  const control = useEnumerated<T>(() => ({ value, options, onChange, model, disabled }));
  const picked = $derived(control.value != null && control.options.includes(control.value) ? control.value : null);
  const items = $derived(control.options.map((option) => ({ value: optionKey(option), label: formatLabel(option) })));
  const styles = $derived(comboboxStyles({ size }));
  let typed = $state('');
  let open = $state(false);
  let input = $state<HTMLInputElement | null>(null);

  // While the list is closed, the box shows the picked option: text typed and left without a pick goes away
  const label = $derived(picked == null ? '' : formatLabel(picked));
  $effect(() => {
    if (!open && input) input.value = label;
  });

  const text = $derived(typed.trim());
  const matching = $derived(
    text
      ? control.options.filter((option) => formatLabel(option).toLowerCase().includes(text.toLowerCase()))
      : control.options
  );
  const exact = $derived(control.options.some((option) => formatLabel(option).toLowerCase() === text.toLowerCase()));
  const offerCreate = $derived(onCreate !== undefined && text !== '' && !exact);

  function pick(key: string): void {
    if (key === CREATE) void onCreate?.(text);
    else if (key) control.pick(key);
    typed = '';
  }
</script>

<Combobox.Root
  type="single"
  bind:value={() => optionKey(picked), pick}
  bind:open
  {items}
  disabled={control.disabled}
  onOpenChange={(next) => {
    if (!next) typed = '';
  }}
>
  <div
    class={cn(
      box({
        variant,
        size,
        row: true,
        hover: false,
        state: control.disabled ? 'locked' : control.pending ? 'busy' : 'idle'
      }),
      className
    )}
  >
    <Combobox.Input
      {...attributes}
      bind:ref={input}
      {placeholder}
      defaultValue={label}
      aria-busy={control.pending || undefined}
      onclick={(event) => {
        // A click shows every option; the text is selected, so typing replaces it
        if (open) return;
        event.currentTarget.select();
        open = true;
      }}
      oninput={(event) => {
        typed = event.currentTarget.value;
        open = true;
      }}
      class={styles.input()}
    />
    <!-- Out of the tab order, as in the WAI-ARIA combobox examples: Down Arrow opens the list from the keyboard -->
    <Combobox.Trigger tabindex={-1} aria-label="Show the options" class={styles.trigger()}>
      <ChevronDown class={styles.icon({ class: 'opacity-50' })} />
    </Combobox.Trigger>
  </div>
  <Combobox.Portal>
    <Combobox.Content {side} sideOffset={4} class={styles.list()}>
      <Combobox.Viewport class="max-h-64 overflow-y-auto">
        {#each matching as option (option)}
          <Combobox.Item value={optionKey(option)} label={formatLabel(option)} class={styles.option()}>
            <span class="min-w-0 flex-1 truncate">{formatLabel(option)}</span>
            <span class={styles.check()}>
              {#if option === picked}<Check class="size-full" />{/if}
            </span>
          </Combobox.Item>
        {/each}
        {#if offerCreate}
          <Combobox.Item value={CREATE} label={text} class={styles.option()}>
            <Plus class={styles.icon()} />
            <span class="min-w-0 flex-1 truncate">Add "{text}"</span>
          </Combobox.Item>
        {/if}
        {#if matching.length === 0 && !offerCreate}
          <p class={styles.option({ class: 'text-fg-muted' })}>No match</p>
        {/if}
      </Combobox.Viewport>
    </Combobox.Content>
  </Combobox.Portal>
</Combobox.Root>
