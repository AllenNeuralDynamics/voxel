<script lang="ts">
  import { Prefs } from '$lib/ui/prefs';
  import { stageIndicator } from '$lib/ui/spatial/stage-motion';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { Button, Tooltip } from '@voxel/kit';
  import { ArrowRight } from '@voxel/kit/icons';
  import { Scene, type Vec3 } from '@voxel/viewer';

  let {
    position,
    target,
    preview,
    indicator,
    color,
    avoid
  }: {
    position: Vec3;
    target?: Vec3;
    preview: boolean;
    indicator: boolean;
    color?: string;
    avoid: Scene.LabelBounds[];
  } = $props();
  const viewer = Scene.useViewer();
  let bounds = $state<HTMLDivElement>();
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const at = $derived(viewer.project(position));
  const edge = $derived(indicator && stageIndicator(at, viewer.width, viewer.height, avoid));

  function center() {
    viewer.center(position);
    viewer.focus();
  }
</script>

{#if target}
  {@const [x, y] = viewer.project(target)}
  {@const dx = x - at[0]}
  {@const dy = y - at[1]}
  {@const length = Math.hypot(dx, dy)}
  <!-- The ring stays visible when a move along the viewing axis projects onto the crosshair. -->
  <svg
    class="pointer-events-none absolute inset-0 size-full text-on-image"
    style:color
    aria-hidden="true"
    fill="none"
    stroke="currentColor"
    stroke-dasharray={preview ? '4 3' : undefined}
  >
    {#if length > 24}
      <line
        x1={at[0] + (dx * 11) / length}
        y1={at[1] + (dy * 11) / length}
        x2={x - (dx * 12) / length}
        y2={y - (dy * 12) / length}
        opacity="0.45"
      />
    {/if}
    <circle cx={x} cy={y} r="11" stroke-width="1.5" />
  </svg>
{/if}

{#if edge}
  {@const coordinates = ['X', 'Y', 'Z'].map((axis, i) => axis + ' ' + unit.format(position[i]))}
  <div class="pointer-events-none absolute inset-0" bind:this={bounds}>
    <Tooltip.Root>
      <Tooltip.Trigger>
        {#snippet child({ props })}
          <Button
            {...props}
            variant="ghost"
            size="icon"
            class="pointer-events-auto absolute z-10 size-7 -translate-1/2 frame-overlay rounded-full"
            style={`left: ${edge.left}px; top: ${edge.top}px`}
            aria-label={'Center on offscreen stage, ' + coordinates.join(', ') + ' ' + unit.label}
            onclick={center}
          >
            <ArrowRight aria-hidden="true" class="size-4" style={`rotate: ${edge.angle}rad`} />
          </Button>
        {/snippet}
      </Tooltip.Trigger>
      <Tooltip.Content
        side={edge.top < viewer.height / 2 ? 'bottom' : 'top'}
        sideOffset={6}
        collisionBoundary={bounds}
        collisionPadding={6}
        portalProps={{ disabled: true }}
      >
        <span class="flex flex-col gap-0.5">
          Center on stage
          <span class="flex flex-wrap gap-x-2 font-mono text-sm text-fg-muted">
            {#each coordinates as value, i (i)}
              <span class="whitespace-nowrap">{value}{i === 2 ? ' ' + unit.label : ''}</span>
            {/each}
          </span>
        </span>
      </Tooltip.Content>
    </Tooltip.Root>
  </div>
{/if}
