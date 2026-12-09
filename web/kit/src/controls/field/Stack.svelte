<script lang="ts">
  import type { Snippet } from 'svelte';

  import Label from '../Label.svelte';
  import { type FieldProblem, PROBLEM_LOOKS } from './problem';

  /**
   * A label above 1 control. A problem shows on the label's line, so the control keeps its place, and the control
   * takes the outline of the problem's level.
   */
  interface Props {
    label: string;
    /** The id of the control, so a click on the label goes to it. */
    id?: string;
    problem?: FieldProblem | null;
    children: Snippet;
  }

  const { label, id, problem = null, children }: Props = $props();
  const uid = $props.id();
  const look = $derived(problem ? PROBLEM_LOOKS[problem.level] : null);
</script>

<div
  class="grid min-w-0 gap-0.5"
  role={problem ? 'group' : undefined}
  aria-label={problem ? label : undefined}
  aria-describedby={problem ? `${uid}-problem` : undefined}
  data-problem={look?.mark}
>
  <div class="flex min-w-0 items-center gap-2">
    <Label for={id} class="shrink-0">{label}</Label>
    {#if problem && look}
      <span
        id="{uid}-problem"
        class={['ml-auto flex min-w-0 items-center gap-1 text-sm', look.text]}
        title={problem.msg}
      >
        <look.icon class="size-3 shrink-0" aria-hidden="true" />
        <span class="truncate">{problem.msg}</span>
      </span>
    {/if}
  </div>
  {@render children()}
</div>
