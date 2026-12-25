<script lang="ts">
  import { Checkbox, TextBox } from '@voxel/kit';

  import { choiceList, type ChoiceLabel, type FilterSpec } from './filters';

  let {
    spec,
    label,
    chosen,
    choice,
    lookup,
    onChange
  }: {
    spec: Extract<FilterSpec, { kind: 'choices' }>;
    label: string;
    chosen: string[];
    choice?: ChoiceLabel;
    lookup?: (term: string) => void | (() => void);
    onChange: (next: string[]) => void;
  } = $props();

  const id = $props.id();
  const choices = $derived(choiceList(spec, chosen));
  let term = $state('');
  const needle = $derived(term.trim().toLowerCase());
  const matches = $derived(
    choices.filter(([value, name]) => name.toLowerCase().includes(needle) || value.toLowerCase() === needle)
  );
  $effect(() => lookup?.(term.trim()));
</script>

{#if lookup || choices.length > 7 || term}
  <div class="px-2 pb-1">
    <TextBox live value={term} onChange={(text) => (term = text)} aria-label="Find {label}" placeholder="Find…" />
  </div>
{/if}
<ul class="min-h-0 overflow-y-auto p-1">
  {#each matches as [value, name], i (value)}
    <li>
      <label
        for="{id}-choice-{i}"
        class="flex min-h-ui-md cursor-pointer items-center gap-2 rounded-sm px-2 hover:bg-element-hover"
      >
        <Checkbox
          id="{id}-choice-{i}"
          class="shrink-0"
          aria-label={name}
          value={chosen.includes(value)}
          onChange={(on) => onChange(on ? [...chosen, value] : chosen.filter((v) => v !== value))}
        />
        {#if choice}
          {@render choice(value, name)}
        {:else}
          <span class="truncate" title={name}>{name}</span>
        {/if}
      </label>
    </li>
  {:else}
    <li class="px-2 py-1.5 text-fg-muted">No matches</li>
  {/each}
</ul>
