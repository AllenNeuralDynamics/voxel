<script lang="ts">
  let {
    axes,
    position,
    class: className,
    unit = { label: 'µm', format: (um: number) => um.toFixed(1) }
  }: {
    class?: string;
    axes: readonly string[];
    /** Physical position in µm, in the same order as the displayed axes. */
    position: readonly number[];
    unit?: { label: string; format: (um: number) => string };
  } = $props();
</script>

<div class={['pointer-events-none flex flex-wrap justify-center gap-x-3 gap-y-0.5 text-sm tabular-nums', className]}>
  {#each position as value, i (i)}
    <span class="whitespace-nowrap">
      <span class="opacity-70">{axes[i]}</span>
      {unit.format(value)}
    </span>
  {/each}
  <span class="opacity-70">{unit.label}</span>
</div>

<style>
  div {
    color: var(--on-image, var(--fg));
  }
</style>
