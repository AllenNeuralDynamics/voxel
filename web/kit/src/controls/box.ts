import { tv } from 'tailwind-variants';

/**
 * The outline of a control that holds a wrong value: in the danger color when the control or a part of it has
 * `aria-invalid="true"` or sits in a field with an error, in the warning color in a field with a warning. The
 * controls with a box of their own use the same marks.
 */
export const problemRing = [
  'aria-invalid:ring-danger-fg has-aria-invalid:ring-danger-fg',
  'in-data-[problem=error]:ring-danger-fg in-data-[problem=warning]:ring-warning-fg'
];

/**
 * TextBox, Select and RadioBar share this box, so they line up and look the same at each size. Looks: `filled` has a
 * fill and an outline, `soft` only the fill, `plain` neither.
 */
export const box = tv({
  base: ['rounded-sm ring-1 ring-inset', problemRing],
  variants: {
    variant: {
      filled: 'bg-element-bg ring-control-line',
      soft: 'bg-element-bg ring-transparent',
      plain: 'ring-transparent'
    },
    size: {
      xs: 'text-sm',
      sm: 'text-base',
      md: 'text-base',
      lg: 'text-lg'
    },
    state: {
      idle: '',
      busy: 'cursor-progress',
      invalid: 'bg-element-bg ring-danger-fg',
      locked: 'opacity-50'
    },
    hover: {
      true: '',
      false: ''
    },
    row: {
      true: 'flex min-w-0 items-stretch',
      false: ''
    }
  },
  compoundVariants: [
    { row: true, size: 'xs', class: 'h-ui-xs' },
    { row: true, size: 'sm', class: 'h-ui-sm' },
    { row: true, size: 'md', class: 'h-ui-md' },
    { row: true, size: 'lg', class: 'h-ui-lg' },
    {
      variant: ['filled', 'soft'],
      state: ['idle', 'busy'],
      class: 'focus-visible:ring-focus has-focus-visible:ring-focus'
    },
    { variant: ['filled', 'soft'], state: 'idle', hover: true, class: 'hover:bg-element-hover' },
    {
      variant: 'plain',
      state: ['idle', 'busy'],
      class: [
        'focus-visible:bg-element-bg focus-visible:ring-focus',
        'has-focus-visible:bg-element-bg has-focus-visible:ring-focus'
      ]
    },
    { variant: 'plain', state: 'idle', hover: true, class: 'hover:bg-element-bg' }
  ],
  defaultVariants: { variant: 'filled', state: 'idle', hover: true }
});
