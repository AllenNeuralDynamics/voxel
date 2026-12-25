<script lang="ts">
  import { onMount, type Snippet } from 'svelte';

  import { Button, Popover } from '@voxel/kit';
  import { ChevronRight, X, type House } from '@voxel/kit/icons';

  import { getViewer } from '../context';
  import Action from './Action.svelte';
  import { moveFocus } from './display.svelte';

  let {
    label,
    icon,
    shortcut,
    onshortcut,
    subpage,
    text,
    menu = false,
    portal = false,
    align = 'start',
    width,
    children
  }: {
    label: string;
    icon: typeof House;
    shortcut?: string;
    onshortcut?: () => void;
    subpage?: { title: string; back(): void };
    text?: string;
    menu?: boolean;
    /** Let the panel use the window when the canvas is too short for its commands. */
    portal?: boolean;
    align?: 'start' | 'end';
    width?: string;
    children: Snippet;
  } = $props();

  const viewer = getViewer();
  const { controls } = viewer;
  const id = $props.id();
  const open = $derived(controls.openPanel === id);
  const outside = $derived(portal && !viewer.fullscreen);
  const name = $derived(shortcut ? label + ' (' + shortcut + ')' : label);
  let trigger = $state<HTMLButtonElement | null>(null);
  let content = $state<HTMLDivElement | null>(null);
  let previous: HTMLElement | undefined;

  function change(next: boolean) {
    if (next) {
      previous = trigger ?? undefined;
      controls.openPanel = id;
    } else if (open) controls.openPanel = undefined;
  }

  onMount(() => {
    const key = shortcut?.toUpperCase();
    if (key)
      controls.shortcuts.set(key, {
        label,
        toggle() {
          onshortcut?.();
          if (open && onshortcut) return;
          change(!open);
          previous = viewer.canvas;
        }
      });
    return () => {
      if (key) controls.shortcuts.delete(key);
      if (open) {
        controls.openPanel = undefined;
        viewer.focus();
      }
    };
  });

  function focusContent(event: Event) {
    const selected = content?.querySelector<HTMLElement>('[data-initial-focus]');
    const first = [
      ...(content?.querySelectorAll<HTMLElement>('.content button:enabled, .content input:enabled') ?? [])
    ].find((item) => item.getClientRects().length);
    const target = selected ?? first;
    if (!target) return;
    event.preventDefault();
    target.focus({ preventScroll: true });
  }
</script>

<Popover.Root {open} onOpenChange={change}>
  <Popover.Trigger bind:ref={trigger}>
    {#snippet child({ props })}
      <Action {...props} {icon} {text} label={text ? text + ' — ' + name : name} />
    {/snippet}
  </Popover.Trigger>
  <Popover.Content
    bind:ref={content}
    portalProps={{ disabled: !outside }}
    customAnchor={trigger?.closest<HTMLElement>('[data-scene-group]')}
    collisionBoundary={outside ? undefined : viewer.element}
    collisionPadding={8}
    sideOffset={7}
    {align}
    trapFocus={false}
    onOpenAutoFocus={focusContent}
    onCloseAutoFocus={(event) => {
      event.preventDefault();
      if (
        !controls.openPanel &&
        (document.activeElement === document.body || content?.contains(document.activeElement))
      ) {
        (previous?.isConnected ? previous : viewer.canvas).focus({ preventScroll: true });
      }
    }}
    onEscapeKeydown={(event) => {
      if (subpage) {
        event.preventDefault();
        subpage.back();
      }
    }}
    data-scene-panel
    role="dialog"
    aria-label={label}
    onkeydown={(event) => {
      if (menu) moveFocus(event, event.currentTarget);
      // Portalled key events do not bubble through the viewer.
      if (outside) viewer.controlKey(event);
    }}
  >
    {#snippet child({ props, wrapperProps })}
      <div {...wrapperProps}>
        <div {...props} class="palette frame-overlay" class:menu class:outside style:width>
          {#if !menu}
            <header class="flex items-center justify-between px-1 pb-2 font-semibold">
              {#if subpage}
                <Button
                  variant="quiet"
                  size="icon-xs"
                  class="mr-1 -ml-2"
                  aria-label={'Back to ' + label}
                  onclick={subpage.back}
                >
                  <ChevronRight class="size-3.5 rotate-180" aria-hidden="true" />
                </Button>
              {/if}
              <span class="mr-auto truncate">{subpage?.title ?? label}</span>
              <Button variant="quiet" size="icon-xs" aria-label="Close panel" onclick={() => change(false)}>
                <X aria-hidden="true" class="size-3.5" />
              </Button>
            </header>
          {/if}
          <div class="content">{@render children()}</div>
        </div>
      </div>
    {/snippet}
  </Popover.Content>
</Popover.Root>

<style>
  .palette {
    border-radius: var(--radius-lg);
    overflow: auto;
    overscroll-behavior: contain;
    padding: 0.65rem;
    width: 17rem;
    max-width: calc(var(--viewer-width) - 2 * var(--scene-inset));
    max-height: min(calc(100cqh - 5.5rem), var(--bits-popover-content-available-height));
  }
  @container (height < 26rem) {
    .palette {
      padding: 0.4rem;
    }
    .palette header {
      padding-bottom: 0.2rem;
    }
  }
  .palette.menu {
    padding: 0.35rem;
    width: 14rem;
  }
  .palette.outside {
    z-index: 50;
    max-width: calc(100vw - 1rem);
    max-height: var(--bits-popover-content-available-height);
  }
</style>
