<script lang="ts" generics="K extends string">
  import { Button } from '@voxel/kit';
  import { ChevronRight, Search } from '@voxel/kit/icons';

  import type { SearchOption, FilterSource, FilterValues } from './filters';

  let {
    id,
    source,
    values,
    options,
    highlighted,
    pick,
    clear
  }: {
    id: string;
    source: FilterSource<K>;
    values: FilterValues<K>;
    options: SearchOption<K>[];
    highlighted: number;
    pick: (option: SearchOption<K>) => void;
    clear: () => void;
  } = $props();

  const active = $derived(Object.keys(values).length);
  const typing = $derived(options[0]?.field === 'q');
</script>

<ul {id} role="listbox" aria-label="Search and filter suggestions" class="min-h-0 overflow-y-auto p-1">
  {#each options as option, i}
    {@const field = option.field}
    {@const chosen = field !== 'q' && values[field]}
    {@const summary = field !== 'q' && chosen && source.summary(field, chosen)}
    <li
      role="option"
      id={id + '-' + i}
      aria-selected={highlighted === i}
      class={i > 0 && i === (typing ? 1 : active) ? 'mt-1 border-t pt-1' : ''}
    >
      <button
        type="button"
        tabindex="-1"
        class={[
          'flex min-h-ui-md w-full items-center gap-2 rounded-sm px-2 text-left hover:bg-element-hover',
          highlighted === i && 'bg-element-selected'
        ]}
        onclick={() => pick(option)}
      >
        {#if field === 'q'}
          <Search class="size-3.5 shrink-0 text-fg-muted" aria-hidden="true" />
          <span class="truncate" title={option.label}>Search for “{option.label}”</span>
        {:else if option.next}
          <span class="w-18 shrink-0 text-fg-muted">{source.label(field)}</span>
          {#if chosen && option.next.length > 1}
            <span class="truncate text-fg-muted" title={summary || undefined}
              >{source.summary(field, chosen, true)}</span
            >
            <span class="shrink-0 text-fg-muted">or</span>
          {/if}
          {@const choice = source.choice?.(field)}
          <span class="truncate font-medium" title={option.label}>
            {#if choice}
              {@render choice(option.next.at(-1)!, option.label)}
            {:else}
              {option.label}
            {/if}
          </span>
        {:else}
          <span class="shrink-0" class:text-fg-muted={!!summary}>{option.label}</span>
          {#if summary}<span class="ml-auto truncate text-accent-fg" title={summary}>{summary}</span>{/if}
          <ChevronRight aria-hidden="true" class={['size-3.5 shrink-0 text-fg-faint', !summary && 'ml-auto']} />
        {/if}
      </button>
    </li>
  {/each}
</ul>
{#if active && !typing}
  <div class="shrink-0 border-t p-1">
    <Button variant="quiet" size="sm" class="w-full" onclick={clear}>Clear filters</Button>
  </div>
{/if}
