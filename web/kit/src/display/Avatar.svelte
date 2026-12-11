<script lang="ts" module>
  import { tv, type VariantProps } from 'tailwind-variants';

  // shadcn's Avatar with its fallback, without the image: round, initials at the size of the control's text
  export const avatarVariants = tv({
    base: 'inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full font-medium select-none',
    variants: {
      tone: {
        // The fill comes from the name (`nameToColor`), so white text
        hue: 'text-white',
        neutral: 'bg-element-bg text-fg',
        inverse: 'bg-fg text-pane'
      },
      size: {
        sm: 'size-ui-sm text-sm',
        md: 'size-ui-md text-base',
        lg: 'size-ui-lg text-lg'
      }
    },
    defaultVariants: {
      tone: 'hue',
      size: 'md'
    }
  });

  export type AvatarVariants = VariantProps<typeof avatarVariants>;

  /** The first letters of the first and last words, or of the only word. */
  export function initials(name: string): string {
    const words = name.trim().split(/\s+/).filter(Boolean);
    const first = (word: string | undefined) => (word ? [...word][0] : '');
    return (first(words[0]) + (words.length > 1 ? first(words.at(-1)) : '')).toUpperCase();
  }
</script>

<script lang="ts">
  import type { HTMLAttributes } from 'svelte/elements';

  import { nameToColor } from '../style/colors';

  interface Props extends HTMLAttributes<HTMLSpanElement>, AvatarVariants {
    /** The person's name: it gives the initials, the hue and the accessible name. */
    name: string;
    class?: string;
  }

  let { name, tone = 'hue', size = 'md', class: className = '', ...restProps }: Props = $props();
</script>

<!-- Inside a control that names the person, pass aria-hidden="true" -->
<span
  role="img"
  aria-label={name}
  class={avatarVariants({ tone, size, class: className })}
  style:background-color={tone === 'hue' ? nameToColor(name) : undefined}
  {...restProps}>{initials(name)}</span
>
