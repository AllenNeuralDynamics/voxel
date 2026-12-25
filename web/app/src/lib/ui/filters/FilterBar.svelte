<script lang="ts" generics="K extends string">
  import { tick } from 'svelte';

  import { Button, Popover } from '@voxel/kit';
  import { ListFilter, Search, X } from '@voxel/kit/icons';

  import FilterEditor from './FilterEditor.svelte';
  import FilterPicker from './FilterPicker.svelte';
  import { chipKey, fitFilters, type SearchOption, type FilterSource, type FilterValues } from './filters';

  let {
    source,
    items,
    values,
    search,
    change,
    focusTable,
    hasResults,
    loading,
    rem
  }: {
    source: FilterSource<K>;
    items: string;
    values: FilterValues<K>;
    search: string;
    rem: number;
    hasResults: boolean;
    loading: boolean;
    change: (fields: Record<string, string[]>) => void;
    focusTable: () => void;
  } = $props();

  let input: HTMLInputElement;
  let box = $state<HTMLDivElement>();
  let trigger = $state<HTMLButtonElement | null>(null);
  let origin: HTMLElement | undefined;
  let chipOffset = $state<number>();
  let open = $state(false);
  const id = $props.id();
  let editor = $state<K>();
  // The input edits the committed search in place. Suggestions never write to the grid.
  let draft = $state<string>();
  let selected = $state(-1);
  // Keep DOM focus in the input so typing, paste and IME still work on a chip.
  let chip = $state<K>();
  const chipButtons: Partial<Record<K, HTMLButtonElement>> = {};
  let restoring = false;
  $effect(() => {
    if (open && !editor && draft?.trim()) return source.lookup?.(undefined, draft);
  });
  const options = $derived(open && !editor ? source.suggestions(draft ?? '') : []);
  const highlighted = $derived(options[selected] ? selected : options[0]?.field === 'q' ? 0 : -1);
  let searchWidth = $state(0);
  let room = $state(0);
  let widths = $state<Partial<Record<K, number>>>({});
  const active = $derived(Object.keys(values) as K[]);
  // With no room for a chip, put the count on the picker itself.
  const compact = $derived(searchWidth < 16 * rem && active.length > 0);
  const { start, end } = $derived(
    fitFilters(
      active.map((field) => widths[field] ?? Infinity),
      compact ? 0 : Math.max(0, room - rem * (room < 22 * rem ? 5.5 : 7)),
      rem * 2.75,
      chip === undefined ? -1 : active.indexOf(chip)
    )
  );
  const extra = $derived(active.length - (end - start));

  function show() {
    if (restoring) return;
    chip = undefined;
    if (open && !editor) return;
    origin = input;
    editor = undefined;
    chipOffset = undefined;
    open = true;
  }

  function keepChipVisible(event: MouseEvent) {
    // Blurring the input before the click would hide a revealed chip under +N.
    if (chip) event.preventDefault();
  }

  function edit(button: HTMLButtonElement, field?: K) {
    // A chip can disappear while editing. Keep the anchor on the search bar.
    chipOffset = field ? button.offsetLeft : undefined;
    origin = chip ? input : button;
    selected = -1;
    if (!chip) draft = undefined;
    editor = field;
    open = true;
    if (!field) {
      chip = undefined;
      input.focus();
    }
  }

  function dismiss() {
    open = false;
    selected = -1;
    if (!chip) draft = undefined;
    chip = undefined;
    editor = undefined;
  }

  function restore(target: HTMLElement | undefined) {
    restoring = true;
    if (target?.isConnected && !target.closest('[inert]')) target.focus();
    else trigger?.focus();
    restoring = false;
  }

  function close() {
    const target = origin;
    dismiss();
    void tick().then(() => restore(target));
  }

  function clear(fields: string[]) {
    dismiss();
    change(Object.fromEntries(fields.map((field) => [field, []])));
    restore(input);
  }

  // Wait for the committed result set before handing keyboard focus to a row.
  let submitted = $state<string>();
  function commitText(text: string) {
    dismiss();
    if (text !== search) change({ q: text ? [text] : [] });
    restore(input);
    submitted = text;
  }

  $effect(() => {
    if (submitted === undefined || submitted !== search || loading) return;
    submitted = undefined;
    if (open || chip || document.activeElement !== input) return;
    if (hasResults) focusTable();
  });

  function pick(option: SearchOption<K>) {
    if (option.field === 'q') commitText(option.label);
    else if (option.next) {
      change({ [option.field]: option.next });
      close();
    } else {
      editor = option.field;
    }
  }

  function focusEditor(panel: HTMLElement) {
    void tick().then(() =>
      panel.querySelector<HTMLElement>('form :is(input,button:not(:disabled,[data-back],[data-clear]))')?.focus()
    );
  }

  function key(event: KeyboardEvent) {
    if (event.isComposing) return;
    const modified = event.altKey || event.ctrlKey || event.metaKey || event.shiftKey;
    const action = modified ? undefined : chipKey(active, chip, input, event);
    if (action) {
      event.preventDefault();
      event.stopPropagation();
      if (action.edit) edit(chipButtons[action.edit]!, action.edit);
      else if (action.remove) clear([action.remove]);
      else {
        open = false;
        selected = -1;
        chip = action.focus;
      }
      return;
    }
    chip = undefined;
    if (event.key === 'Tab') {
      dismiss();
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Escape', 'Enter'].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Escape') {
      if (open) close();
      else focusTable();
    } else if (event.key === 'Enter') {
      if (options[highlighted]) pick(options[highlighted]);
      else commitText((draft ?? search).trim());
    } else {
      show();
      if (event.altKey) return;
      selected =
        event.key === 'ArrowDown'
          ? Math.min(options.length - 1, highlighted + 1)
          : highlighted < 0
            ? options.length - 1
            : Math.max(0, highlighted - 1);
      void tick().then(() => document.getElementById(id + '-' + selected)?.scrollIntoView({ block: 'nearest' }));
    }
  }
</script>

<Popover.Root
  {open}
  onOpenChange={(next) => {
    if (!next) {
      dismiss();
      return;
    }
    const focused = document.activeElement;
    show();
    if (focused instanceof HTMLElement && focused.matches('tr[tabindex]')) origin = focused;
    restore(input);
    input.select();
  }}
>
  <div
    role="search"
    bind:this={box}
    bind:clientWidth={searchWidth}
    class="@container/search ml-1 flex h-ui-md min-w-0 flex-1 items-center gap-1 rounded-sm border border-control-line bg-element-bg px-1 focus-within:border-focus"
  >
    {#if !active.length}
      <Search aria-hidden="true" class="ml-1 size-4 shrink-0 text-fg-muted @max-[19rem]/search:hidden" />
    {/if}
    <div class="relative flex min-w-0 flex-1 items-center overflow-clip" bind:clientWidth={room}>
      <span role="status" class="sr-only">
        {#if chip && values[chip] && !editor}
          {source.label(chip)} filter, {source.summary(chip, values[chip]!)} selected. Enter to edit, Backspace to remove.
        {/if}
      </span>
      <ul class="contents">
        {#each active as field, i (field)}
          {@const label = source.label(field)}
          {@const summary = source.summary(field, values[field]!)}
          {@const hidden = i < start || i >= end}
          <li
            class={[
              'w-max shrink-0 pr-1 text-sm',
              compact ? 'max-w-full' : 'max-w-[calc(100%-2.75rem)]',
              hidden && 'invisible absolute left-0'
            ]}
            inert={hidden}
            bind:offsetWidth={widths[field]}
          >
            <div
              class={[
                'flex h-ui-xs items-center rounded-sm whitespace-nowrap ring-1 ring-inset',
                chip === field ? 'bg-element-selected ring-line-selected' : 'bg-pane ring-control-line'
              ]}
            >
              <button
                bind:this={chipButtons[field]}
                type="button"
                class="flex h-full min-w-0 items-center gap-1.5 rounded-l-sm px-1.5 hover:bg-element-hover"
                title={summary}
                aria-label={'Edit ' + label + ' filter, ' + summary}
                aria-haspopup="dialog"
                onmousedown={keepChipVisible}
                onclick={(e) => edit(e.currentTarget, field)}
              >
                <span class="shrink-0 text-fg-muted">{label}</span>
                <span class="max-w-36 truncate font-medium">{source.summary(field, values[field]!, true)}</span>
              </button>
              <button
                type="button"
                class="grid size-ui-xs shrink-0 place-items-center rounded-r-sm text-fg-muted hover:bg-element-hover hover:text-fg"
                aria-label={'Remove ' + label + ' filter'}
                onmousedown={keepChipVisible}
                onclick={() => clear([field])}
              >
                <X aria-hidden="true" class="size-3" />
              </button>
            </div>
          </li>
        {/each}
      </ul>
      {#if extra && !compact}
        <button
          type="button"
          class="h-ui-xs w-[2.75rem] shrink-0 rounded-sm text-sm font-medium text-accent-fg hover:bg-element-hover"
          aria-label="+{extra} more {extra === 1 ? 'filter' : 'filters'}"
          aria-haspopup="listbox"
          onmousedown={keepChipVisible}
          onclick={(e) => edit(e.currentTarget)}>+{extra}</button
        >
      {/if}
      <input
        bind:this={input}
        data-filter-search
        role="combobox"
        aria-label="Search or filter {items}"
        aria-keyshortcuts="/"
        autocomplete="off"
        aria-autocomplete="list"
        aria-expanded={open && !editor}
        aria-controls={open && !editor ? id : undefined}
        aria-activedescendant={highlighted >= 0 ? id + '-' + highlighted : undefined}
        class="h-full w-0 min-w-0 flex-1 bg-transparent pl-1 outline-none placeholder:text-fg-faint"
        class:caret-transparent={!!chip}
        placeholder={chip ? '' : active.length || room < 12 * rem ? 'Search…' : 'Search or filter ' + items + '…'}
        value={draft ?? search}
        onfocus={show}
        onblur={() => {
          if (!open) {
            chip = undefined;
            draft = undefined;
          }
        }}
        onclick={show}
        oninput={(e) => {
          draft = e.currentTarget.value;
          selected = -1;
          show();
          document.getElementById(id)?.scrollTo(0, 0);
        }}
        onkeydown={key}
      />
    </div>
    {#if draft || search}
      <Button aria-label="Clear search" size="icon-sm" variant="quiet" onclick={() => clear(['q'])}>
        <X aria-hidden="true" class="size-3.5" />
      </Button>
    {:else}
      <kbd
        aria-hidden="true"
        class="grid size-ui-sm place-items-center text-sm text-fg-faint @max-[16rem]/search:hidden">/</kbd
      >
    {/if}
    <Popover.Trigger
      bind:ref={trigger}
      data-filters
      aria-label={compact ? `Filter, ${active.length} active` : 'Filter'}
      aria-keyshortcuts="F Alt+ArrowDown"
      title="Filter (F)"
      class={[
        'flex h-ui-sm min-w-ui-sm shrink-0 items-center justify-center gap-1 rounded-sm hover:bg-element-hover aria-expanded:bg-element-selected',
        compact && 'px-1',
        active.length ? 'text-accent-fg' : 'text-fg-muted hover:text-fg'
      ]}
    >
      <ListFilter class="size-4" aria-hidden="true" />
      {#if compact}<span class="text-sm font-medium">{active.length}</span>{/if}
    </Popover.Trigger>
  </div>
  <Popover.Content
    customAnchor={box}
    role={editor ? 'dialog' : undefined}
    align="start"
    alignOffset={chipOffset ?? 0}
    sideOffset={4}
    collisionPadding={8}
    aria-label="Filter {items}"
    trapFocus={!!editor}
    onOpenAutoFocus={(e) => e.preventDefault()}
    onCloseAutoFocus={(e) => e.preventDefault()}
    onInteractOutside={(e) => {
      if (e.target instanceof Node && box?.contains(e.target)) e.preventDefault();
    }}
    onEscapeKeydown={(e) => {
      e.preventDefault();
      close();
    }}
    class="flex max-h-[min(30rem,var(--bits-popover-content-available-height))] w-[min(24rem,calc(100vw-1.25rem))] flex-col gap-0 p-0 data-[state=closed]:hidden"
  >
    {#if open && editor}
      {@const field = editor}
      {#key field}
        <div use:focusEditor class="flex min-h-0 flex-col">
          <FilterEditor
            {source}
            {field}
            chosen={values[field] ?? []}
            back={() => {
              editor = undefined;
              chip = undefined;
              void tick().then(() => restore(input));
            }}
            onChange={(next) => change({ [field]: next })}
            {close}
          />
        </div>
      {/key}
    {:else if open}
      <FilterPicker {id} {source} {values} {options} {highlighted} {pick} clear={() => clear(active)} />
    {/if}
  </Popover.Content>
</Popover.Root>
