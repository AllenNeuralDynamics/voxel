<script lang="ts">
  import { RadioBar, Slider } from '@voxel/kit';
  let {
    opacity = $bindable(),
    filled = $bindable(),
    fallback
  }: {
    opacity: number;
    filled?: boolean;
    fallback: boolean;
  } = $props();
</script>

<div>
  <div class="flex items-center justify-between">
    <span>Opacity</span>
    <span class="text-fg-muted tabular-nums">{Math.round(opacity * 100)}%</span>
  </div>
  <Slider
    aria-label="Opacity"
    min={0}
    max={100}
    step={1}
    value={Math.round(opacity * 100)}
    onChange={(percent) => (opacity = percent / 100)}
  />
</div>
{#if filled !== undefined}
  <div class="grid gap-1">
    <span>Appearance</span>
    <RadioBar
      aria-label="Appearance"
      options={['Filled', 'Outline']}
      value={filled && !fallback ? 'Filled' : 'Outline'}
      disabled={fallback}
      onChange={(value) => (filled = value === 'Filled')}
    />
  </div>
{/if}
