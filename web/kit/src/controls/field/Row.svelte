<script lang="ts">
  import type { Snippet } from 'svelte';

  import * as Tooltip from '../../shadcn/tooltip';
  import { cn } from '../../utils/cn';
  import { type FieldProblem, PROBLEM_LOOKS } from './problem';

  /**
   * Place inside Field.Rows to share the label column. A problem describes the whole group and marks its controls.
   * Space for the indicator is reserved so validation does not shift the controls.
   */
  interface Props {
    label: string;
    problem?: FieldProblem | null;
    /** Shows nothing, but the label keeps its width in the label column, so the controls do not move when the row
     * comes back. For a row that only some choices show. */
    hidden?: boolean;
    /** After the label. */
    trailing?: Snippet;
    /** Applied to the wrapping flex container shared by the controls. */
    controlsClass?: string;
    children: Snippet;
  }

  const { label, problem = null, hidden = false, trailing, controlsClass, children }: Props = $props();
  const uid = $props.id();
  const look = $derived(problem ? PROBLEM_LOOKS[problem.level] : null);
</script>

{#if hidden}
  <!-- Only the label, unseen and 0 high, in the label column: it keeps its width there. Field.Rows gives it no
       space. -->
  <div class="invisible col-start-1 h-0 overflow-clip pr-4 text-base" data-hidden>{label}</div>
{:else}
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
{/if}
