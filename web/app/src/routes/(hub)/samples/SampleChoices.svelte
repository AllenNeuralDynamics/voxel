<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';
  import { tick } from 'svelte';

  import type { SampleChoice } from '$lib/api/generated';
  import { queries } from '$lib/api/queries';
  import { distinctLabels } from '$lib/ui/labels';
  import { Button, Combobox } from '@voxel/kit';
  import { X } from '@voxel/kit/icons';

  let {
    label,
    selected = $bindable(),
    exclude = [],
    single = false,
    fixed
  }: {
    label: string;
    selected: SampleChoice[];
    exclude?: string[];
    single?: boolean;
    fixed?: string;
  } = $props();

  const inputId = $props.id();
  let search = $state('');
  let term = $state('');
  $effect(() => {
    const value = search.trim();
    const timer = setTimeout(() => (term = value), value ? 160 : 0);
    return () => clearTimeout(timer);
  });
  const results = createQuery(() => queries.samples({ q: term, limit: 40 }));
  const hidden = $derived(new Set([...exclude, ...selected.map((s) => s.id)]));
  const choices = $derived((results.data ?? []).filter((row) => !hidden.has(row.id)));
  const labels = $derived(distinctLabels([...selected, ...choices].map((row) => [row.id, row.name])));
  function add(id: string) {
    const item = choices.find((row) => row.id === id);
    if (item) selected = [...selected, { id, name: item.name }];
    search = '';
  }

  async function remove(id: string) {
    selected = selected.filter((item) => item.id !== id);
    await tick();
    document.getElementById(inputId)?.focus();
  }
</script>

<div class="grid min-w-0 grid-cols-1 gap-1.5">
  {#if selected.length}
    <ul class="grid gap-1" aria-label={label}>
      {#each selected as item (item.id)}
        <li class="flex min-h-ui-sm min-w-0 items-center justify-between rounded-sm bg-tint px-1.5">
          <span class="truncate" title={item.name + ' / ' + item.id}>{labels.get(item.id)}</span>
          {#if item.id !== fixed}<Button
              type="button"
              size="icon-xs"
              variant="quiet"
              aria-label={'Remove ' + item.name}
              onclick={() => remove(item.id)}
            >
              <X aria-hidden="true" class="size-3.5" />
            </Button>{/if}
        </li>
      {/each}
    </ul>
  {/if}
  {#if !single || !selected.length}
    <div
      oninput={(event) => {
        if (event.target instanceof HTMLInputElement) search = event.target.value;
      }}
      onfocusout={() => (search = '')}
    >
      <Combobox
        id={inputId}
        aria-label={label}
        placeholder="Find a sample…"
        options={choices.map((item) => item.id)}
        value={null}
        formatLabel={(id) => (term === id ? labels.get(id) + ' (' + id + ')' : (labels.get(id) ?? id))}
        onChange={add}
      />
    </div>
    {#if results.isLoadingError}
      <Button type="button" variant="secondary" onclick={() => results.refetch()}>Retry loading samples</Button>
    {/if}
  {/if}
</div>
