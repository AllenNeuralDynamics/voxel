<script lang="ts">
  import { Button, TextBox } from '@voxel/kit';
  import { isValidHex } from '@voxel/kit/colors';
  import { Check } from '@voxel/kit/icons';

  import type { Image } from '../images';

  let { image }: { image: Image } = $props();
  const library = $derived(image.channel?.colormaps);
  const choice = $derived(image.colormap);
  const color = $derived(image.stops.at(-1));
  let search = $state('');
  let invalid = $state('');
  const query = $derived(search.trim().toLowerCase());
  const matches = $derived(
    query && library ? library.all.filter((item) => item.name.toLowerCase().includes(query)) : []
  );

  function select(id?: string) {
    invalid = '';
    image.setColormap(id);
  }
  function custom(text: string) {
    const raw = text.trim();
    const hex = raw.startsWith('#') ? raw : '#' + raw;
    if (isValidHex(hex)) select(hex);
    else invalid = raw;
  }
</script>

{#snippet gradient(stops: string[])}
  <span
    class="h-2.5 w-6 shrink-0 rounded-xs ring-1 ring-line-faint"
    style:background={'linear-gradient(to right, ' + stops.join(',') + ')'}
  ></span>
{/snippet}

{#snippet option(id?: string)}
  {#if library}
    {@const name = id ? library.name(id) : 'Automatic'}
    <Button
      variant="quiet"
      size="sm"
      aria-pressed={choice === id}
      class="min-w-0 justify-start gap-2 px-1.5 text-sm text-fg"
      title={name}
      onclick={() => select(id)}
    >
      {@render gradient(id ? library.stops(id) : image.automaticStops)}
      <span class="truncate">{name}</span>
      {#if choice === id}<Check class="ml-auto size-3.5 text-accent-fg" aria-hidden="true" />{/if}
    </Button>
  {/if}
{/snippet}

{#if library}
  <div class="flex min-h-0 flex-col gap-2 text-sm">
    <TextBox
      live
      class="shrink-0"
      placeholder="Search colormaps…"
      aria-label="Search colormaps"
      value={search}
      onChange={(value) => (search = value)}
    />
    {@render option()}
    <div class="max-h-48 min-h-20 overflow-y-auto overscroll-contain">
      {#if query}
        <div class="grid grid-cols-2 gap-1">
          {#each matches as item (item.id)}
            {@render option(item.id)}
          {:else}
            <span class="col-span-2 p-1 text-fg-muted">No matching colormaps</span>
          {/each}
        </div>
      {:else}
        {#each library.shownGroups as group (group.id)}
          <div class="mb-1 px-1.5 text-sm text-fg-muted">{group.label}</div>
          <div class="mb-2 grid grid-cols-2 gap-x-1 last:mb-0">
            {#each group.ids as id (id)}{@render option(id)}{/each}
          </div>
        {/each}
      {/if}
    </div>
    <div class="flex shrink-0 items-center gap-2 border-t border-line-muted pt-2">
      <span class="flex-1">Custom color</span>
      <span class="size-3.5 rounded-xs ring-1 ring-line-muted" style:background={color}></span>
      <TextBox
        class="w-24 font-mono"
        aria-label="Custom hex color"
        aria-invalid={!!invalid}
        placeholder={color}
        value={invalid || (choice && isValidHex(choice) ? choice : '')}
        onChange={custom}
      />
    </div>
    {#if invalid}<span class="text-danger-fg">Use three or six hex digits.</span>{/if}
  </div>
{/if}
