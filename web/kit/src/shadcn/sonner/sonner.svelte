<script lang="ts">
  import { Toaster as Sonner, type ToasterProps as SonnerProps } from 'svelte-sonner';

  import { CircleAlert, CircleCheck, Info, Loader, TriangleAlert, X } from '../../icons';
  import { themes } from '../../style/theme.svelte';
  import { cn } from '../../utils/cn';

  let { ...restProps }: SonnerProps = $props();

  /**
   * A button that is only its text or icon: no padding, no fill. On hover its color goes from muted to full. A
   * clear area around it, as big as a small control, still takes the click (WCAG 2.2 target size).
   */
  const BARE_BUTTON = cn(
    'cursor-pointer rounded-xs text-fg-muted outline-none hover:text-fg focus-visible:ring-2 focus-visible:ring-focus',
    'after:absolute after:inset-x-[min(0px,calc((100%-var(--ui-sm))/2))] after:inset-y-[min(0px,calc((100%-var(--ui-sm))/2))]'
  );

  /**
   * The kit's look for each part of a toast. Sonner's own look is off (`unstyled`), as Sonner advises for Tailwind,
   * so these classes are all of it.
   * - The icon sits on the first line of the text, like a problem line. A plain toast has an empty icon box, which
   *   hides, and the icon's gap is its margin, so a toast without one has no indent.
   * - The text stops after 3 lines: a long error has its full text in the place the app keeps failures. An error has
   *   a red title.
   * - The close button sits in the top right corner. The text keeps a column of its own, clear of it by the X and a
   *   gap (pr-6). The X's strokes stop 5/24 of the icon short of its box, so it moves right by that much: they end on
   *   the padding.
   * - The action goes on a row of its own at the right, under the text, so it takes no width from the text. It ends on
   *   the padding too, so it lines up with the X.
   */
  const CLASSES = {
    toast: 'grid w-(--width) grid-cols-[auto_minmax(0,1fr)] items-start gap-y-1.5 frame-floating p-3 text-base text-fg',
    icon: 'col-start-1 mr-2 flex h-lh items-center empty:hidden',
    content: 'col-start-2 flex min-w-0 flex-col gap-0.5 pr-6',
    title: 'line-clamp-3 font-medium',
    description: 'line-clamp-3 whitespace-pre-line text-fg-muted',
    actionButton: cn(BARE_BUTTON, 'relative col-start-2 justify-self-end underline-offset-3 hover:underline'),
    closeButton: cn(
      BARE_BUTTON,
      'absolute top-3 right-3 flex h-lh translate-x-[calc(var(--spacing)*4*5/24)] items-center'
    ),
    error: '**:data-title:text-danger-fg'
  };
</script>

<!-- Sonner sets the width on the list inline, so the kit's width needs !important. 30rem holds about 53 characters a
     line, and it grows with the text. -->
<Sonner
  theme={themes.resolvedMode}
  class="toaster group [--width:30rem]!"
  closeButton
  closeButtonAriaLabel="Close"
  toastOptions={{ unstyled: true, classes: CLASSES }}
  {...restProps}
  >{#snippet loadingIcon()}
    <Loader class="size-4 animate-spin" />
  {/snippet}
  {#snippet successIcon()}
    <CircleCheck class="size-4 translate-y-[0.1em]" />
  {/snippet}
  {#snippet errorIcon()}
    <CircleAlert class="size-4 translate-y-[0.1em] text-danger-fg" />
  {/snippet}
  {#snippet infoIcon()}
    <Info class="size-4 translate-y-[0.1em]" />
  {/snippet}
  {#snippet warningIcon()}
    <TriangleAlert class="size-4 translate-y-[0.1em]" />
  {/snippet}
  {#snippet closeIcon()}
    <X class="size-4 translate-y-[0.1em]" />
  {/snippet}
</Sonner>
