<script lang="ts">
  import { displayName } from '@voxel/kit/format';

  import { STATUS_TONES } from './levels';

  /** A status as a colored dot. `word` shows its name after the dot; `dot` shows only the dot, with the name as its
   * tooltip and for screen readers. */
  let { value, shown = 'word' }: { value: string; shown?: 'word' | 'dot' } = $props();
</script>

{#if shown === 'word'}
  <span class="flex items-center gap-1.5 whitespace-nowrap">
    <span class={['size-2 rounded-full bg-current', STATUS_TONES[value] ?? 'text-fg-faint']} aria-hidden="true"></span>
    {displayName(value)}
  </span>
{:else}
  <span class="grid size-ui-xs shrink-0 place-items-center" title={displayName(value)}>
    <span class={['size-2 rounded-full bg-current', STATUS_TONES[value] ?? 'text-fg-faint']} aria-hidden="true"></span>
    <span class="sr-only">{displayName(value)}</span>
  </span>
{/if}
