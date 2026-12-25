<script module lang="ts">
  import type { StagePosition } from '$lib/api/feed/frames';
  import type { PlannedImage } from '$lib/ui/spatial/volumes';

  export type Destination = { point: Partial<StagePosition> } & (
    | { kind: 'clicked' | 'cell' }
    | { kind: 'volume'; image: PlannedImage }
  );
</script>

<script lang="ts">
  import { onDestroy, untrack } from 'svelte';

  import { goto } from '$app/navigation';
  import { Prefs } from '$lib/ui/prefs';
  import { useStation } from '$lib/ui/shell/context';
  import CoordinateMenuItem from '$lib/ui/spatial/CoordinateMenuItem.svelte';
  import { clickedPosition, withinTravel } from '$lib/ui/spatial/stage-motion';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { volumeDestinations } from '$lib/ui/spatial/volumes';
  import { ContextMenu } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { Scene, type Vec3 } from '@voxel/viewer';

  import { usePlan } from './plan.svelte';

  let {
    target,
    position,
    cell,
    images,
    taskTarget,
    onpreview
  }: {
    target: Scene.Cursor;
    position?: Vec3;
    cell?: Partial<StagePosition>;
    images: PlannedImage[];
    taskTarget: (task: string) => Scene.FitTarget;
    onpreview: (destination?: Destination) => void;
  } = $props();

  const viewer = Scene.useViewer();
  const station = useStation();
  const plan = usePlan();
  const { session, effective } = $derived(plan);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  // Resolve the click once per menu so incoming stage positions cannot shift it.
  const clicked = $derived.by(() => {
    const { screen } = target;
    return untrack(() => position && clickedPosition(viewer, screen, position));
  });
  const at = $derived(target.plane?.coordinates ?? target.hit?.position);
  const hits = $derived.by(() => {
    const { hit, screen } = target;
    return hit?.layerId === 'planned' ? untrack(() => viewer.hitTest(screen)) : [];
  });
  const volumes = $derived(effective ? volumeDestinations(effective, images, hits) : []);
  const locked = $derived(plan.readOnly || station.feed.state !== 'connected' || session?.stage.moving);
  onDestroy(() => onpreview());

  // Clear the preview rings without sending the menu far from the cursor at high zoom.
  export function offset() {
    if (!position) return 16;
    const [x, y, z] = position;
    function distance(point: Partial<StagePosition>) {
      const [px] = viewer.project([point.x ?? x, point.y ?? y, point.z ?? z]);
      return Math.abs(px - target.screen[0]);
    }
    let gap = cell ? distance(cell) : 0;
    for (const { point } of volumes) gap = Math.max(gap, distance(point));
    return 16 + Math.min(gap, 64);
  }
</script>

{#snippet destination(item: Destination)}
  {#if session}
    {@const source = session}
    {@const { point } = item}
    {@const label =
      item.kind === 'volume'
        ? 'Volume ' + item.image.index
        : item.kind === 'clicked'
          ? 'Clicked position'
          : 'Grid cell'}
    {@const disabled = locked || !withinTravel(point, source.stage.limits)}
    {@const preview = () => onpreview(item)}
    <ContextMenu.Sub>
      <ContextMenu.SubTrigger openDelay={120} onfocus={preview} onblur={() => onpreview()}>
        <span class="flex-1 whitespace-nowrap">{label}</span>
        {#if item.kind === 'volume'}
          <span class="max-w-36 truncate text-sm text-fg-muted">{item.image.task}</span>
        {/if}
      </ContextMenu.SubTrigger>
      <ContextMenu.SubContent
        aria-label={label}
        class="min-w-52 frame-overlay! outline-none"
        collisionPadding={6}
        onfocusin={preview}
        onfocusout={() => onpreview()}
      >
        <CoordinateMenuItem
          position={Object.values(point)}
          axes={Object.keys(point).map((axis) => axis.toUpperCase())}
          {unit}
        />
        <ContextMenu.Separator />
        <ContextMenu.Item {disabled} onSelect={() => reportFailure(source.stage.move(point))}>
          {#if item.kind === 'volume'}Move stage to volume
          {:else if item.kind === 'clicked'}Move stage here
          {:else}Move stage to cell{/if}
        </ContextMenu.Item>
        {#if item.kind === 'volume'}
          {@const { task } = item.image}
          <ContextMenu.Item onSelect={() => viewer.fit(taskTarget(task))}>
            <span class="max-w-60 truncate">Fit {task}</span>
          </ContextMenu.Item>
        {:else}
          {@const draft = source.draftTask('bounding_box', { ...source.stage.position, ...point })}
          <ContextMenu.Item
            disabled={disabled || !draft || (item.kind === 'cell' && draft.region.outline.points.length !== 2)}
            onSelect={() => {
              if (!draft) return;
              const href = plan.taskHref(draft.id);
              reportFailure(source.addTask(draft).then(() => goto(href)));
            }}
          >
            {item.kind === 'clicked' ? 'Add task here' : 'Add task at cell'}
          </ContextMenu.Item>
        {/if}
      </ContextMenu.SubContent>
    </ContextMenu.Sub>
  {/if}
{/snippet}

{#if clicked && session}
  {@render destination({ kind: 'clicked', point: clicked })}
{:else if at}
  <CoordinateMenuItem position={at} axes={target.plane?.axes} {unit} />
{/if}
{#if cell}
  {@render destination({ kind: 'cell', point: cell })}
{/if}
{#if (session && (clicked || cell)) || at}
  <ContextMenu.Separator />
{/if}
{#if session && volumes.length}
  {#each volumes as { image, point } (image.index)}
    {@render destination({ kind: 'volume', image, point })}
  {/each}
  <ContextMenu.Separator />
{/if}
