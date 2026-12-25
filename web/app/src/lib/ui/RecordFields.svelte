<script lang="ts">
  import type { Snippet } from 'svelte';

  import { ObjectView } from '@voxel/kit';

  let { rows = [], children }: { rows?: [string, unknown][]; children?: Snippet } = $props();
</script>

<dl class="frame-tinted text-sm wrap-anywhere tabular-nums">
  {#each rows as [label, value], i (i)}
    <div>
      <dt>{label}</dt>
      <dd class="whitespace-pre-wrap">
        {#if value !== null && typeof value === 'object'}
          <ObjectView data={value} />
        {:else}
          {value ?? '–'}
        {/if}
      </dd>
    </div>
  {/each}
  {@render children?.()}
</dl>

<style>
  dl {
    container-type: inline-size;
  }
  dl > :global(div) {
    display: grid;
    grid-template-columns: clamp(6rem, 30cqi, 11rem) minmax(0, 1fr);
    align-items: baseline;
    gap: 0.75rem;
    padding: 0.45rem 0.75rem;
  }
  dl > :global(div + div) {
    border-top: 1px solid var(--line-faint);
  }
  dl > :global(div > dt) {
    color: var(--fg-muted);
  }
</style>
