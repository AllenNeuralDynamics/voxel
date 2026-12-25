<script lang="ts">
  import type { ComponentProps, Snippet } from 'svelte';

  import { ContextMenu } from '@voxel/kit';

  let {
    children,
    ...placement
  }: Pick<ComponentProps<typeof ContextMenu.Content>, 'customAnchor' | 'portalProps' | 'sideOffset'> & {
    children: Snippet;
  } = $props();
  let content = $state<HTMLDivElement | null>(null);
</script>

<ContextMenu.Content
  {...placement}
  bind:ref={content}
  class="min-w-52 frame-overlay! outline-none"
  aria-label="View actions"
  collisionPadding={6}
  oncontextmenu={(event) => event.preventDefault()}
  onCloseAutoFocus={(event) => {
    // An outside click may already have focused another viewer or control.
    const active = document.activeElement;
    if (active && active !== document.body && !content?.contains(active)) event.preventDefault();
  }}
>
  {@render children()}
</ContextMenu.Content>
