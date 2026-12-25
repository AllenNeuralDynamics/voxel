<script lang="ts">
  import { scaleBar } from '../controls/scale';
  import { project, type Frame } from './camera/camera';
  import type { Vec3 } from './geometry';

  let { frame, origin, angle }: { frame: Frame; origin: Vec3; angle: number } = $props();

  const id = $props.id();
  // Work in pattern coordinates before reducing the offset modulo a grid cell.
  const offset = $derived.by(() => {
    const [x, y] = project(frame, origin);
    const c = Math.cos(angle),
      s = Math.sin(angle);
    return [x * c + y * s, y * c - x * s];
  });
  // One major division is exactly one scale bar. Keep the pattern origin
  // near the viewport even when zoomed far into a large world coordinate.
  const step = $derived(scaleBar(frame.camera.scale, frame.width).pixels);
  const minor = $derived(step / 5);
</script>

<svg class="pointer-events-none absolute inset-0 size-full" aria-hidden="true">
  <defs>
    {#each [minor, step] as size, i}
      {@const half = size / 2}
      <pattern
        id="{id}-{i}"
        patternUnits="userSpaceOnUse"
        patternTransform={angle ? 'rotate(' + (angle * 180) / Math.PI + ')' : undefined}
        width={size}
        height={size}
        x={(offset[0] % size) - half}
        y={(offset[1] % size) - half}
      >
        {#if i}
          <path d="M0 {half}H{size} M{half} 0V{size}" stroke="currentColor" opacity="0.055" />
        {/if}
        <circle cx={half} cy={half} r={i ? 1.1 : 0.8} fill="currentColor" opacity={Math.min(0.21, size / 75)} />
      </pattern>
    {/each}
  </defs>
  <rect width="100%" height="100%" fill="url(#{id}-0)" />
  <rect width="100%" height="100%" fill="url(#{id}-1)" />
</svg>

<style>
  svg {
    color: var(--on-image, var(--fg));
  }
</style>
