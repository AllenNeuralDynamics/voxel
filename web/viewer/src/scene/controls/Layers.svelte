<script lang="ts">
  import { tick } from 'svelte';

  import { Button } from '@voxel/kit';
  import { ChevronRight, Eye, EyeOff, Layers } from '@voxel/kit/icons';

  import { getViewer } from '../context';
  import Panel from './Panel.svelte';

  const viewer = getViewer();
  const layers = $derived(viewer.layers);
  let picked = $state<string>();
  const active = $derived(layers.find((layer) => layer.id === picked && layer.settings));
  let list = $state<HTMLUListElement>();
  let details = $state<HTMLDivElement>();

  async function inspect(id?: string) {
    const previous = picked;
    picked = id;
    await tick();
    if (id) details?.querySelector<HTMLElement>('button:enabled, input:enabled, [tabindex="0"]')?.focus();
    else list?.querySelector<HTMLElement>(`[data-layer="${CSS.escape(previous ?? '')}"]`)?.focus();
  }

  $effect(() => {
    // A shortcut can switch directly between panels without an intermediate closed state.
    if (!details) picked = undefined;
  });
</script>

{#if layers.length}
  <Panel
    label="Layers"
    icon={Layers}
    shortcut="L"
    subpage={active ? { title: active.label ?? active.id, back: () => inspect() } : undefined}
  >
    {#if active?.settings}
      <div class="grid gap-2.5 px-1" bind:this={details}>
        {@render active.settings(viewer.fallback, viewer.element)}
      </div>
    {:else}
      <ul class="grid gap-0.5" bind:this={list}>
        {#each layers as layer (layer.id)}
          {@const shown = layer.visible && layer.opacity > 0}
          {@const Visibility = shown ? Eye : EyeOff}
          <li class="flex items-center gap-1">
            <Button
              variant="ghost"
              class="min-w-0 flex-1 justify-start gap-2 font-normal *:grow"
              aria-label={layer.label}
              aria-pressed={shown}
              aria-keyshortcuts={layer.shortcut}
              onclick={() => {
                if (!shown && layer.opacity <= 0) layer.opacity = 1;
                layer.visible = !shown;
              }}
            >
              <Visibility class="size-4 text-fg-muted" aria-hidden="true" />
              <span class="mr-auto truncate">{layer.label}</span>
              {#if layer.shortcut}
                <kbd class="shrink-0 font-sans text-sm text-fg-muted" aria-hidden="true">{layer.shortcut}</kbd>
              {/if}
              {#if layer.count !== undefined && layer.count > 1}
                <span class="text-sm text-fg-muted tabular-nums">{layer.count}</span>
              {/if}
            </Button>
            {#if layer.settings}
              <Button
                variant="quiet"
                size="icon-sm"
                data-layer={layer.id}
                aria-label={layer.label + ' settings'}
                onclick={() => inspect(layer.id)}
              >
                <ChevronRight aria-hidden="true" class="size-4" />
              </Button>
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
  </Panel>
{/if}
