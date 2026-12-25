<script lang="ts">
  import type { HTMLButtonAttributes } from 'svelte/elements';

  import { Button, Tooltip } from '@voxel/kit';
  import { ChevronDown, type House } from '@voxel/kit/icons';

  let {
    label,
    shortcut,
    text,
    icon: Icon,
    active,
    tooltip = 'default',
    ...props
  }: {
    label: string;
    shortcut?: string;
    text?: string;
    icon: typeof House;
    active?: boolean;
    tooltip?: 'default' | 'native' | 'off';
    disabled?: boolean;
    onclick?: HTMLButtonAttributes['onclick'];
  } = $props();
  const hint = $derived(shortcut ? label + ' (' + shortcut + ')' : label);
</script>

<Tooltip.Root disabled={tooltip !== 'default'}>
  <Tooltip.Trigger {...props}>
    {#snippet child({ props: trigger })}
      <Button
        {...trigger}
        variant="quiet"
        size="icon"
        data-viewer-caption={text ? '' : undefined}
        aria-label={label}
        aria-keyshortcuts={shortcut}
        title={tooltip === 'native' ? hint : undefined}
        aria-pressed={active}
        class="pointer-events-auto h-(--action) w-(--action) rounded-sm aria-expanded:bg-element-selected aria-expanded:text-fg aria-pressed:bg-accent-tint aria-pressed:text-accent-fg"
      >
        {#if text}
          <span class="compact-icon"><Icon aria-hidden="true" class="size-4" /></span>
          <span class="caption truncate">{text}</span>
          <span class="arrow"><ChevronDown class="size-3" aria-hidden="true" /></span>
        {:else}
          <Icon aria-hidden="true" class="size-4" />
        {/if}
      </Button>
    {/snippet}
  </Tooltip.Trigger>
  <Tooltip.Content side="bottom" sideOffset={8}>{hint}</Tooltip.Content>
</Tooltip.Root>

<style>
  .caption,
  .arrow {
    display: none;
  }
  /* Size the caption against the pane so the group only occupies its visible width. */
  @container (width >= 30rem) {
    :global(button[data-viewer-caption]) {
      width: auto;
      max-width: min(25cqi, 11rem);
      font-size: 1rem;
      gap: 0.35rem;
    }
    :global(button[data-viewer-caption] > span) {
      margin-inline: 0.35rem;
    }
    .compact-icon {
      display: none;
    }
    .caption {
      display: block;
      flex: 1;
      text-align: left;
    }
    .arrow {
      display: flex;
    }
  }
</style>
