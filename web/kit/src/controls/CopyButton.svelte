<script lang="ts">
  import { Check, Copy, X } from '../icons';
  import { copyText } from '../utils/clipboard';
  import { cn } from '../utils/cn';

  interface Props {
    /** What the button copies. */
    text: string;
    /** Its tooltip and accessible name, such as "Copy path". */
    label?: string;
    class?: string;
  }

  let { text, label = 'Copy', class: className = '' }: Props = $props();

  // The last copy, shown for a moment: a check when the text is on the clipboard, a cross when the browser refused it.
  let result = $state<'copied' | 'failed' | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => () => clearTimeout(timer));

  async function copy(): Promise<void> {
    result = (await copyText(text)) ? 'copied' : 'failed';
    clearTimeout(timer);
    timer = setTimeout(() => (result = null), 1500);
  }

  // The icons share 1 cell; the one shown grows in as the others shrink out.
  const icon = (shown: boolean, tone = ''): string =>
    cn(
      'col-start-1 row-start-1 size-3 transition-[opacity,scale] duration-150 motion-reduce:transition-none',
      tone,
      !shown && 'scale-50 opacity-0'
    );
</script>

<button
  type="button"
  class={cn(
    'relative grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted outline-none hover:bg-element-hover hover:text-fg focus-visible:ring-2 focus-visible:ring-focus',
    className
  )}
  title={label}
  aria-label={label}
  onclick={copy}
>
  <Copy class={icon(result === null)} aria-hidden="true" />
  <Check class={icon(result === 'copied', 'text-success-fg')} aria-hidden="true" />
  <X class={icon(result === 'failed', 'text-danger-fg')} aria-hidden="true" />
  <span class="sr-only" aria-live="polite"
    >{result === 'copied' ? 'Copied' : result === 'failed' ? 'Copy failed' : ''}</span
  >
</button>
