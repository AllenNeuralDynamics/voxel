<script lang="ts">
  import { docs } from '$lib/docs';
  import DocsHeader from '$lib/DocsHeader.svelte';
  import { Button, type ButtonVariants } from '@voxel/kit';
  import { ArrowRight, Pause, Play, Redo, RotateCcw, Undo } from '@voxel/kit/icons';

  type Variant = NonNullable<ButtonVariants['variant']>;

  const VARIANTS: { variant: Variant; label: string }[] = [
    { variant: 'default', label: 'Start' },
    { variant: 'secondary', label: 'Apply' },
    { variant: 'outline', label: 'Export' },
    { variant: 'ghost', label: 'Cancel' },
    { variant: 'quiet', label: 'Restore all' },
    { variant: 'danger', label: 'Delete' },
    { variant: 'success', label: 'Resume' },
    { variant: 'link', label: 'Open the log' }
  ];
  const SIZES = ['xs', 'sm', 'md', 'lg'] as const;
  const ICON_SIZES = ['icon-sm', 'icon', 'icon-lg'] as const;
  const ICON_VARIANTS: Variant[] = ['ghost', 'quiet', 'outline', 'secondary', 'default'];

  let playing = $state(false);
  let restoring = $state(false);
  let showAll = $state(true);
</script>

<DocsHeader title="Buttons" />

<div class={docs.body}>
  <section class={docs.section}>
    <h2 class={docs.heading}>Variants</h2>
    <div class="frame-raised px-3 py-1">
      <table class={docs.table}>
        <thead class={docs.thead}>
          <tr>
            <th class="{docs.th} w-32"></th>
            {#each SIZES as size (size)}<th class="{docs.th} font-mono">{size}</th>{/each}
          </tr>
        </thead>
        <tbody class={docs.tbody}>
          {#each VARIANTS as { variant, label } (variant)}
            <tr>
              <th scope="row" class="{docs.td} font-normal"><code class={docs.code}>{variant}</code></th>
              {#each SIZES as size (size)}
                <td class={docs.td}><Button {variant} {size}>{label}</Button></td>
              {/each}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  <div class="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-x-6 gap-y-12">
    <section class={docs.section}>
      <h2 class={docs.heading}>Icon only</h2>
      <div class="frame-raised px-3 py-1">
        <table class={docs.table}>
          <thead class={docs.thead}>
            <tr>
              <th class="{docs.th} w-28"></th>
              {#each ICON_SIZES as size (size)}<th class="{docs.th} font-mono">{size}</th>{/each}
            </tr>
          </thead>
          <tbody class={docs.tbody}>
            {#each ICON_VARIANTS as variant (variant)}
              <tr>
                <th scope="row" class="{docs.td} font-normal"><code class={docs.code}>{variant}</code></th>
                {#each ICON_SIZES as size (size)}
                  <td class={docs.td}>
                    <Button {variant} {size} aria-label="Undo"><Undo class="size-4" /></Button>
                  </td>
                {/each}
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </section>

    <section class={docs.section}>
      <h2 class={docs.heading}>States</h2>
      <div class="frame-raised px-3 py-1">
        <table class={docs.table}>
          <thead class={docs.thead}>
            <tr>
              <th class="{docs.th} w-28"></th>
              {#each ['rest', 'disabled', 'loading', 'pressed'] as state (state)}
                <th class="{docs.th} font-mono">{state}</th>
              {/each}
            </tr>
          </thead>
          <tbody class={docs.tbody}>
            {#each VARIANTS.slice(0, 3) as { variant, label } (variant)}
              <tr>
                <th scope="row" class="{docs.td} font-normal"><code class={docs.code}>{variant}</code></th>
                <td class={docs.td}><Button {variant}>{label}</Button></td>
                <td class={docs.td}><Button {variant} disabled>{label}</Button></td>
                <td class={docs.td}><Button {variant} loading>{label}</Button></td>
                <td class="{docs.td} text-fg-faint">–</td>
              </tr>
            {/each}
            <tr>
              <th scope="row" class="{docs.td} font-normal"><code class={docs.code}>quiet</code></th>
              <td class={docs.td}><Button variant="quiet" aria-pressed={false}>Plots</Button></td>
              <td class={docs.td}><Button variant="quiet" disabled>Plots</Button></td>
              <td class={docs.td}><Button variant="quiet" loading>Plots</Button></td>
              <td class={docs.td}><Button variant="quiet" aria-pressed={true}>Plots</Button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>

  <section class={docs.section}>
    <h2 class={docs.heading}>In use</h2>
    <div class="flex flex-wrap items-center gap-3 frame-raised p-4">
      <Button size="md" onclick={() => (playing = !playing)}>
        {#if playing}<Pause class="size-4" />Stop preview{:else}<Play class="size-4" />Start preview{/if}
      </Button>
      <span class="flex">
        <Button variant="ghost" size="icon" aria-label="Undo"><Undo class="size-4" /></Button>
        <Button variant="ghost" size="icon" aria-label="Redo"><Redo class="size-4" /></Button>
      </span>
      <Button
        variant="quiet"
        loading={restoring}
        onclick={() => {
          restoring = true;
          setTimeout(() => (restoring = false), 1200);
        }}
      >
        <RotateCcw class="size-3.5" />Restore all
      </Button>
      <Button variant="quiet" size="xs" aria-pressed={showAll} onclick={() => (showAll = !showAll)}>3 of 4</Button>
      <Button variant="link" class="ml-auto">Open the log<ArrowRight class="size-3.5" /></Button>
    </div>
  </section>
</div>
