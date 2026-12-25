<script lang="ts">
  import { ContextMenu, copyText, toast } from '@voxel/kit';
  import { Copy } from '@voxel/kit/icons';

  import type { SpatialUnit } from './units';

  let {
    position,
    axes = ['X', 'Y', 'Z'],
    unit
  }: {
    position: readonly number[];
    axes?: readonly string[];
    unit: SpatialUnit;
  } = $props();

  const readings = $derived(axes.map((axis, i) => [axis, unit.format(position[i])] as const));
  const text = $derived(readings.map(([axis, value]) => axis + ' ' + value).join('  ') + ' ' + unit.label);

  async function copyCoordinates() {
    if (await copyText(text)) toast.success('Coordinates copied');
    else toast.error('Could not copy coordinates');
  }
</script>

<ContextMenu.Item
  aria-label={'Copy coordinates ' + text}
  textValue="Copy coordinates"
  onSelect={copyCoordinates}
  class="gap-3"
>
  <dl class="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 text-sm tabular-nums">
    {#each readings as [axis, value], i (axis)}
      <div class="flex items-baseline gap-1.5">
        <dt class="text-fg-muted">{axis}</dt>
        <dd class="whitespace-nowrap">
          {value}{#if i === readings.length - 1}<span class="ms-1 text-fg-muted">{unit.label}</span>{/if}
        </dd>
      </div>
    {/each}
  </dl>
  <Copy class="ms-auto" aria-hidden="true" />
</ContextMenu.Item>
