<script lang="ts" generics="K extends string">
  import { tick, untrack, type Snippet } from 'svelte';

  import { Button, Label, RangeCalendar } from '@voxel/kit';
  import { ArrowLeft, Check, ChevronRight } from '@voxel/kit/icons';

  import FilterChoices from './FilterChoices.svelte';
  import type { FilterSource } from './filters';

  let {
    source,
    field,
    heading,
    chosen,
    back,
    onChange,
    close,
    before,
    after
  }: {
    source: FilterSource<K>;
    field: K;
    heading?: string;
    chosen: string[];
    back?: () => void;
    onChange: (next: string[]) => void;
    close: () => void;
    before?: Snippet;
    after?: Snippet;
  } = $props();

  const id = $props.id();
  const label = $derived(source.label(field));
  const spec = $derived(source.editor(field));
  let form = $state<HTMLFormElement>();
  let custom = $state(false);
  const preset = $derived(spec?.kind === 'date' && spec.presets.has(chosen[0]));
  // Refreshing the table can replace the filter spec while an edit is in progress.
  let lower = $state(untrack(() => (preset ? '' : (chosen[0] ?? ''))));
  let upper = $state(untrack(() => chosen[1] ?? ''));
  const reversed = $derived(lower && upper && lower > upper);

  function lookup(term: string) {
    return source.lookup?.(field, term);
  }

  function showRange(next: boolean) {
    custom = next;
    void tick().then(() => form?.querySelector<HTMLElement>(next ? 'input' : '[data-custom]')?.focus());
  }

  function apply(next: string[]) {
    onChange(next);
    close();
  }

  function submit(event: SubmitEvent) {
    event.preventDefault();
    if (!custom) close();
    else if (!reversed) apply(lower || upper ? [lower, upper] : []);
  }
</script>

{#snippet dateRange()}
  <div class="flex flex-col gap-2 px-3 pb-2">
    <div class="grid grid-cols-2 gap-x-2 gap-y-1">
      <Label for="{id}-from">From</Label>
      <Label for="{id}-to">To</Label>
      <input id="{id}-from" type="date" bind:value={lower} max={upper || undefined} />
      <input id="{id}-to" type="date" bind:value={upper} min={lower || undefined} />
    </div>
    <RangeCalendar bind:start={lower} bind:end={upper} {label} />
  </div>
{/snippet}

{#if !custom}{@render before?.()}{/if}
{#if spec}
  <form
    bind:this={form}
    aria-label={label}
    data-custom-range={custom || undefined}
    onsubmit={submit}
    class="flex min-h-0 flex-col overflow-y-auto"
  >
    <div class="flex min-h-ui-md shrink-0 items-center gap-1 px-3 pt-1.5 text-sm font-medium">
      {#if custom || back}
        <Button
          type="button"
          data-back
          class="-ml-1.5"
          variant="quiet"
          size="icon-sm"
          aria-label={custom ? 'Back to date presets' : 'Back to filters'}
          onclick={() => (custom ? showRange(false) : back?.())}
        >
          <ArrowLeft class="size-3.5" aria-hidden="true" />
        </Button>
      {/if}
      {custom ? label : (heading ?? label)}
      {#if chosen.length && !custom}
        <Button type="button" data-clear variant="quiet" size="xs" class="-mr-1 ml-auto" onclick={() => apply([])}
          >Clear</Button
        >
      {/if}
    </div>
    {#if spec.kind === 'choices'}
      <FilterChoices
        {spec}
        {label}
        choice={source.choice?.(field)}
        {chosen}
        {onChange}
        lookup={spec.searchable ? lookup : undefined}
      />
    {:else}
      {#if custom}
        {@render dateRange()}
      {:else}
        <div class="flex flex-col p-1">
          {#each spec.presets as [key, name] (key)}
            <Button
              type="button"
              variant="ghost"
              size="md"
              class="justify-start text-base font-normal"
              aria-pressed={chosen[0] === key}
              onclick={() => apply([key])}
            >
              {name}
              {#if chosen[0] === key}<Check class="absolute right-2 size-3.5" aria-hidden="true" />{/if}
            </Button>
          {/each}
          <Button
            type="button"
            data-custom
            variant="ghost"
            size="md"
            class="justify-start text-base font-normal"
            onclick={() => showRange(true)}
          >
            Custom range…
            {#if !preset && chosen.length}
              <Check class="absolute right-7 size-3.5" aria-hidden="true" />
              <span class="sr-only">active</span>
            {/if}
            <ChevronRight class="absolute right-2 size-3.5 text-fg-muted" aria-hidden="true" />
          </Button>
        </div>
      {/if}
    {/if}
    {#if custom}
      {#if reversed}
        <span role="alert" class="px-3 pb-2 text-sm text-danger-fg">Range is reversed</span>
      {/if}
      <div class="flex shrink-0 items-center justify-end border-t border-line-muted px-3 py-2">
        {#if chosen.length || lower || upper}
          <Button type="button" variant="quiet" class="mr-auto" onclick={() => apply([])}>Clear</Button>
        {/if}
        <Button type="submit" variant="secondary" disabled={!!reversed || (!lower && !upper)}>Apply</Button>
      </div>
    {/if}
  </form>
{/if}
{#if !custom}{@render after?.()}{/if}

<style>
  input[type='date'] {
    min-width: 0;
    height: var(--spacing-ui-md);
    padding-inline: 0.5rem;
    border: 1px solid var(--control-line);
    border-radius: var(--radius-sm);
    background: var(--element-bg);
    font-variant-numeric: tabular-nums;
  }
  /* The calendar is already visible immediately below both fields. */
  input[type='date']::-webkit-calendar-picker-indicator {
    display: none;
  }
  input[type='date']:focus-visible {
    outline: 1px solid var(--focus);
  }
</style>
