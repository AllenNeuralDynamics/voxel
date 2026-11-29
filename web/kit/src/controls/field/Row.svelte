<script lang="ts">
  import type { Snippet } from 'svelte';

  import * as Tooltip from '../../shadcn/tooltip';
  import { cn } from '../../utils/cn';
  import { type FieldProblem, PROBLEM_LOOKS } from './problem';

  /**
   * A label at the left of its controls: 1 row of a `Field.Rows`. The controls share the width and wrap. A problem
   * shows as an icon after the label, with its message in a tooltip, and the controls take the outline of its level.
   * The icon's place is kept free, so the label column is as wide with a problem as without.
   */
  interface Props {
    label: string;
    problem?: FieldProblem | null;
    /** After the label. */
    trailing?: Snippet;
    /** How the controls share the width. */
    controlsClass?: string;
    children: Snippet;
  }

  const { label, problem = null, trailing, controlsClass, children }: Props = $props();
  const uid = $props.id();
  const look = $derived(problem ? PROBLEM_LOOKS[problem.level] : null);
</script>

<div
  class="col-span-full grid min-w-0 grid-cols-subgrid items-start"
  role="group"
  aria-label={label}
  aria-describedby={problem ? `${uid}-problem` : undefined}
  data-problem={look?.mark}
>
  <div class="relative flex min-h-ui-sm items-center gap-1.5 pr-4 text-base text-fg-muted">
    <span>{label}</span>
    {#if problem && look}
      <Tooltip.Root delayDuration={100}>
        <Tooltip.Trigger
          class={['absolute top-1/2 right-0 grid -translate-y-1/2 place-items-center rounded-xs', look.text]}
          aria-label={problem.msg}
        >
          <look.icon class="size-3" aria-hidden="true" />
        </Tooltip.Trigger>
        <Tooltip.Content side="top">{problem.msg}</Tooltip.Content>
      </Tooltip.Root>
      <span id="{uid}-problem" class="sr-only">{problem.msg}</span>
    {/if}
    {@render trailing?.()}
  </div>

  <div class={cn('flex min-w-0 flex-wrap gap-2 *:min-w-0 *:grow *:basis-42', controlsClass)}>
    {@render children()}
  </div>
</div>
