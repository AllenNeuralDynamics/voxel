<script lang="ts">
  import type { Snippet } from 'svelte';

  import { ObjectView } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';

  /** Rows of a label and its value; a value that is an object shows as a tree. Rows with their own cells go in
   * children, as `<tr><td>Label</td><td>…</td></tr>`, after the plain rows. */
  let {
    rows = [],
    children,
    class: className
  }: { rows?: [string, unknown][]; children?: Snippet; class?: string } = $props();
</script>

<div class={cn('table-labels frame-tinted', className)}>
  <table class="table-lined table-fixed">
    <tbody>
      {#each rows as [label, value], index (index)}
        <tr>
          <td class="wrap-break-word">{label}</td>
          <td class="wrap-break-word whitespace-pre-wrap tabular-nums">
            {#if typeof value === 'object' && value !== null}<ObjectView data={value} />{:else}{value}{/if}
          </td>
        </tr>
      {/each}
      {@render children?.()}
    </tbody>
  </table>
</div>
